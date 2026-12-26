"""mac_bank 的 cocotb 测试（Verifier，按合同与 spec/architecture.md 写，黑盒，只经端口驱动）。

总线模型（spec 第 4 节）：
- 每个时钟周期驱动一项：空闲、写、读或读写同拍。输入在上升沿之后驱动，由下一个上升沿采样。
- 读的期望值在发出读的那一拍按快照语义取自参考模型（该拍及之前的写都已生效，同拍写排在读之前）。
- 响应按读的顺序匹配：每个 reg_rvalid 周期配给最早未回应的读；没有未回应的读时出现 reg_rvalid 即为多余脉冲；
  某个读超过 1023 个周期未回应即为超时。因此测试不依赖读延迟 R 的具体值。
- 空闲拍与读拍上 reg_addr / reg_wdata 驱动随机无关值（选通为 0 时设计必须忽略它们）。
"""

import random
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

from mac_bank_model import (A_ACC, A_ADD, A_CLEAR, A_CNT, A_GLOBAL_OPS, A_ID, A_MAC, ID_VALUE, INT32_MAX,
                            INT32_MIN, MASK64, NCH, MacBankModel, mac_word, reg_name)

TOP = "mac_bank"
METRICS = {}

READ_TIMEOUT = 1023
TEMPT_ADDRS = [A_CLEAR] + [A_ADD + i for i in range(NCH)] + [A_MAC + i for i in range(NCH)]
ALL_READ_ADDRS = [A_ID, A_GLOBAL_OPS] + [A_ACC + i for i in range(NCH)] + [A_CNT + i for i in range(NCH)]


class Bus:
    def __init__(self, dut, seed):
        self.dut = dut
        self.model = MacBankModel()
        self.rng = random.Random(seed ^ 0x5A5A)
        self.cycle = 0
        self.pending = deque()      # (发出周期, 地址, 期望值, 说明)
        self.armed = False          # 第一次复位生效之后才检查 rvalid
        self.prev_rst = False
        self.reads_done = 0
        self.lat_min = None
        self.lat_max = None
        self.ctx = ""

    async def start(self):
        Clock(self.dut.clk, 10, unit="ns").start()
        d = self.dut
        d.rst_n.value = 1
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        for _ in range(2):
            await self.step()
        await self.reset()

    async def step(self, op=None, rst=False):
        """一个时钟周期。op: None | ('w', addr, data) | ('r', addr) | ('rw', addr, data)。"""
        d = self.dut
        await RisingEdge(d.clk)
        self.cycle += 1
        if self.prev_rst:
            self.armed = True
        d.rst_n.value = 0 if rst else 1
        rd = wr = 0
        addr = self.rng.choice(TEMPT_ADDRS)
        data = self.rng.getrandbits(64)
        if op is not None:
            kind = op[0]
            addr = op[1] & 0x3FFFF
            if kind in ("w", "rw"):
                wr = 1
                data = op[2] & MASK64
            if kind in ("r", "rw"):
                rd = 1
        d.reg_read.value = rd
        d.reg_write.value = wr
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        if rst:
            self.model.reset()
        else:
            if wr:
                self.model.write(addr, data)
            if rd:
                self.pending.append((self.cycle, addr, self.model.read(addr), self.ctx))
        self.prev_rst = rst
        await ReadOnly()
        rvalid = int(d.reg_rvalid.value)
        if self.armed and rvalid:
            assert self.pending, (
                f"cycle {self.cycle}: reg_rvalid=1 with no read outstanding "
                f"(extra pulse, or a read during reset answered); {self.reads_done} reads answered so far; "
                f"context: {self.ctx}")
            c0, a, want, ctx = self.pending.popleft()
            got = int(d.reg_rdata.value)
            lat = self.cycle - c0
            self.lat_min = lat if self.lat_min is None else min(self.lat_min, lat)
            self.lat_max = lat if self.lat_max is None else max(self.lat_max, lat)
            self.reads_done += 1
            assert got == want, (
                f"read issued in cycle {c0} of {reg_name(a)} (index {a:#07x}), answered in cycle {self.cycle}: "
                f"reg_rdata {got:#018x}, want {want:#018x}; context: {ctx}")
        if self.armed and self.pending:
            c0, a, _, ctx = self.pending[0]
            assert self.cycle - c0 < READ_TIMEOUT, (
                f"cycle {self.cycle}: read of {reg_name(a)} (index {a:#07x}) issued in cycle {c0} "
                f"not answered within {READ_TIMEOUT} cycles (reg_rvalid never came); context: {ctx}")

    # ---- helpers ---------------------------------------------------------------------------------------------
    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def write(self, addr, data, gap=0):
        await self.step(("w", addr, data))
        await self.idle(gap)

    async def read(self, addr, gap=0):
        await self.step(("r", addr))
        await self.idle(gap)

    async def rw(self, addr, data, gap=0):
        await self.step(("rw", addr, data))
        await self.idle(gap)

    async def read_all(self, addrs=None):
        """每拍一个读，读回全部可读寄存器（或给定地址）。"""
        for a in (ALL_READ_ADDRS if addrs is None else addrs):
            await self.step(("r", a))

    async def drain(self, extra=40):
        """等所有读回应，再空闲 extra 拍（期间出现的 rvalid 都是多余脉冲）。"""
        n = 0
        while self.pending:
            await self.step()
            n += 1
            assert n <= READ_TIMEOUT + 4, f"cycle {self.cycle}: reads still outstanding after drain; {self.ctx}"
        await self.idle(extra)

    async def reset(self, cycles=12, during=None):
        """同步复位 cycles 拍。during: 复位期间每拍的操作（应被忽略）。"""
        await self.drain(extra=4)
        for k in range(cycles):
            op = during[k % len(during)] if during else None
            await self.step(op, rst=True)
        # 释放：下一拍 step() 驱动 rst_n=1

    def log_latency(self, name):
        self.dut._log.info(f"{name}: {self.reads_done} reads answered, observed latency "
                           f"{self.lat_min}..{self.lat_max} cycles (bench count; not a requirement value)")


def rnd_s32(rng):
    r = rng.random()
    if r < 0.15:
        return rng.choice([INT32_MIN, INT32_MAX, -1, 0, 1, INT32_MIN + 1, INT32_MAX - 1])
    if r < 0.30:
        return rng.randint(-1000, 1000)
    return rng.randint(INT32_MIN, INT32_MAX)


def rnd_u64(rng):
    r = rng.random()
    if r < 0.15:
        return rng.choice([0, 1, MASK64, 1 << 63, (1 << 63) - 1, MASK64 - 1, 1 << 32, 0xFFFFFFFF])
    return rng.getrandbits(64)


def rnd_write(rng, ch=None, p_clear=0.1):
    """随机的 ADD / MAC / CLEAR 写。"""
    if ch is None:
        ch = rng.randrange(NCH)
    r = rng.random()
    if r < p_clear:
        m = rng.getrandbits(8)
        if rng.random() < 0.5:
            m |= 1 << ch
        return (A_CLEAR, (rng.getrandbits(56) << 8) | m)
    if r < p_clear + (1 - p_clear) / 2:
        return (A_ADD + ch, rnd_u64(rng))
    return (A_MAC + ch, mac_word(rnd_s32(rng), rnd_s32(rng)))


async def setup(dut, seed):
    bus = Bus(dut, seed)
    await bus.start()
    return bus


# ======================================================================================================================
# ADD
# ======================================================================================================================
@cocotb.test()
async def test_add(dut):
    """ADD[i]：ACC[i] <- (ACC[i] + v) mod 2^64，其余通道不变。"""
    rng = random.Random(1001)
    bus = await setup(dut, 1001)
    bus.ctx = "add: after reset"
    await bus.read_all([A_ACC + i for i in range(NCH)])

    # 每个通道的定向值：0、1、2^63-1、+1 到 2^63、-1、2^63（回绕）
    directed = [0, 1, (1 << 63) - 1, 1, MASK64, 1 << 63, 0x0123456789ABCDEF]
    for i in range(NCH):
        for v in directed:
            bus.ctx = f"add: ADD[{i}] += {v:#x}"
            await bus.write(A_ADD + i, v, gap=1)
            await bus.read_all([A_ACC + j for j in range(NCH)])
            await bus.idle(1)

    # 明确的模 2^64 回绕
    bus.ctx = "add: wrap on channel 3 (0xfff...f0 + 0x20)"
    await bus.write(A_ADD + 3, (MASK64 - 0xF - bus.model.acc[3]) & MASK64, gap=2)   # ACC[3] = 0xffff_ffff_ffff_fff0
    await bus.read(A_ACC + 3, gap=1)
    await bus.write(A_ADD + 3, 0x20, gap=2)                                         # -> 0x10
    await bus.read(A_ACC + 3, gap=1)
    bus.ctx = "add: wrap on channel 5 (2^63 + 2^63)"
    await bus.write(A_ADD + 5, (-bus.model.acc[5]) & MASK64, gap=2)                 # -> 0
    await bus.write(A_ADD + 5, 1 << 63, gap=1)
    await bus.write(A_ADD + 5, 1 << 63, gap=2)                                      # -> 0
    await bus.read_all([A_ACC + j for j in range(NCH)])

    # 随机值、随机通道、随机间隔
    for k in range(200):
        i = rng.randrange(NCH)
        v = rnd_u64(rng)
        bus.ctx = f"add: random #{k} ADD[{i}] += {v:#x}"
        await bus.write(A_ADD + i, v, gap=rng.randint(0, 3))
        await bus.read(A_ACC + i)
        if k % 16 == 15:
            await bus.read_all([A_ACC + j for j in range(NCH)])
    await bus.drain()
    assert any(bus.model.acc), "add: bench check: model accumulators all zero (stimulus degenerate)"
    bus.log_latency("test_add")


# ======================================================================================================================
# MAC
# ======================================================================================================================
MAC_EDGES = [
    (INT32_MIN, INT32_MIN), (INT32_MIN, INT32_MAX), (INT32_MAX, INT32_MIN), (INT32_MAX, INT32_MAX),
    (-1, -1), (-1, 1), (1, -1), (INT32_MIN, -1), (-1, INT32_MIN), (INT32_MIN, 1), (1, INT32_MIN),
    (0, INT32_MIN), (INT32_MIN, 0), (0, 0), (0, -1), (-1, 0), (0, INT32_MAX), (INT32_MAX, -1),
    (INT32_MIN + 1, INT32_MIN + 1), (INT32_MIN + 1, INT32_MAX), (3, -5), (-7, 11), (-65536, 65536),
    (0x12345678, -0x0FEDCBA9), (-0x40000000, 0x40000000), (0x7FFF, -0x8000), (2, INT32_MIN),
]


@cocotb.test()
async def test_mac(dut):
    """MAC[i]：ACC[i] += 精确有符号 a×b（a = wdata[63:32]、b = wdata[31:0]），模 2^64。"""
    rng = random.Random(2002)
    bus = await setup(dut, 2002)

    # 1) 单个积：每个边界对写到一个已知通道，写前后读该通道
    for k, (a, b) in enumerate(MAC_EDGES):
        i = k % NCH
        bus.ctx = f"mac: edge #{k} MAC[{i}] a={a} b={b} (product {a * b:#x})"
        await bus.read(A_ACC + i, gap=1)
        await bus.write(A_MAC + i, mac_word(a, b), gap=2)
        await bus.read(A_ACC + i, gap=1)
    await bus.read_all([A_ACC + j for j in range(NCH)])
    await bus.drain()

    # 2) 模 2^64 回绕：复位后各通道从 0 开始
    await bus.reset()
    seqs = {
        0: [(INT32_MIN, INT32_MIN)] * 6,                       # 2^62 ×6：越过 2^64（回绕到 0 再到 2^63）
        1: [(INT32_MIN, INT32_MAX)] * 3,                       # 负值：0 以下回绕
        2: [(INT32_MAX, INT32_MAX)] * 5,                       # 越过 2^63（有符号溢出）
        3: [(-1, -1)] * 3 + [(-1, 1)] * 5,                     # 正、负，在 0 附近回绕
        4: [(INT32_MIN, INT32_MIN)] * 4 + [(INT32_MIN, 1)],    # 恰回绕到 0，再减
        5: [(INT32_MIN, -1)] * 4 + [(INT32_MAX, INT32_MIN)] * 6,
        6: [(INT32_MIN, INT32_MAX), (INT32_MIN, INT32_MIN)] * 3,
        7: [(0, INT32_MIN), (INT32_MIN, 0), (-1, -1)],
    }
    for i, seq in seqs.items():
        for n, (a, b) in enumerate(seq):
            bus.ctx = f"mac: wrap channel {i} step {n} a={a} b={b}"
            await bus.write(A_MAC + i, mac_word(a, b), gap=1)
            await bus.read(A_ACC + i, gap=1)
    bus.ctx = "mac: wrap sequences, all ACC"
    await bus.read_all([A_ACC + j for j in range(NCH)])
    await bus.drain()
    assert bus.model.acc[0] == 1 << 63 and bus.model.acc[4] == ((1 << 64) - (1 << 31)), \
        "mac: bench check: wrap sequences did not reach the planned values"

    # 3) 随机有符号操作数
    for k in range(300):
        i = rng.randrange(NCH)
        a, b = rnd_s32(rng), rnd_s32(rng)
        bus.ctx = f"mac: random #{k} MAC[{i}] a={a} b={b}"
        await bus.write(A_MAC + i, mac_word(a, b), gap=rng.randint(0, 3))
        await bus.read(A_ACC + i)
        if k % 20 == 19:
            await bus.read_all([A_ACC + j for j in range(NCH)])
    await bus.drain()
    bus.log_latency("test_mac")


# ======================================================================================================================
# CLEAR
# ======================================================================================================================
async def populate(bus, rng, chans=range(NCH), n=2):
    for i in chans:
        for _ in range(n):
            if rng.random() < 0.5:
                await bus.write(A_ADD + i, rng.getrandbits(64) | 1)
            else:
                await bus.write(A_MAC + i, mac_word(rng.randint(1, INT32_MAX), rng.randint(INT32_MIN, -1)))


@cocotb.test()
async def test_clear(dut):
    """CLEAR：wdata[7:0] 为 1 的通道 ACC、CNT 清零，其余不变，高位忽略，GLOBAL_OPS 不变。"""
    rng = random.Random(3003)
    bus = await setup(dut, 3003)
    masks = [0x01, 0x80, 0x5A, 0xA5, 0x00, 0xFFFFFFFFFFFFFF00, 0x8000000000000081, 0x0000000100000010,
             0x0F, 0xF0, 0x3C, 0xFF, 0xFF, 0x42, 0xFFFFFFFFFFFFFFFE]
    for k, m in enumerate(masks):
        bus.ctx = f"clear: populate before mask #{k}"
        await populate(bus, rng, n=1 + k % 3)
        await bus.idle(2)
        await bus.read_all()
        bus.ctx = f"clear: CLEAR wdata={m:#018x}"
        await bus.write(A_CLEAR, m, gap=2)
        await bus.read_all()
        # 清零后的通道从 0 重新累加
        i = k % NCH
        v = rng.getrandbits(64)
        bus.ctx = f"clear: ADD[{i}] += {v:#x} after CLEAR {m:#x}"
        await bus.write(A_ADD + i, v, gap=2)
        await bus.read_all([A_ACC + i, A_CNT + i, A_GLOBAL_OPS])
        await bus.drain(extra=4)
    # 连续两次 CLEAR，以及清已为零的通道
    bus.ctx = "clear: two CLEARs back to back (0x0f then 0xf0)"
    await populate(bus, rng)
    await bus.write(A_CLEAR, 0x0F)
    await bus.write(A_CLEAR, 0xF0, gap=2)
    await bus.read_all()
    bus.ctx = "clear: CLEAR of channels already zero"
    await bus.write(A_CLEAR, 0x33, gap=2)
    await bus.read_all()
    await bus.drain()
    assert bus.model.gops > 0, "clear: bench check: no ADD/MAC made"
    bus.log_latency("test_clear")


# ======================================================================================================================
# COUNT
# ======================================================================================================================
@cocotb.test()
async def test_count(dut):
    """CNT[i] 与 GLOBAL_OPS 的计数语义：ADD 与 MAC 计数（值为 0 也计），CLEAR 不计数、只清 CNT 不清 GLOBAL_OPS。"""
    rng = random.Random(4004)
    bus = await setup(dut, 4004)
    bus.ctx = "count: after reset"
    await bus.read_all()
    # 值为 0 的 ADD 与积为 0 的 MAC 也计数
    for i in range(NCH):
        bus.ctx = f"count: zero-valued ADD/MAC on channel {i}"
        await bus.write(A_ADD + i, 0)
        await bus.write(A_MAC + i, mac_word(0, INT32_MIN), gap=1)
        await bus.read_all([A_CNT + i, A_GLOBAL_OPS, A_ACC + i])
    # 偏斜的通道分布，分批检查
    weights = [10, 1, 5, 0, 3, 8, 1, 2]
    for batch in range(12):
        n = rng.randint(1, 25)
        for _ in range(n):
            i = rng.choices(range(NCH), weights=weights)[0]
            a, v = rnd_write(rng, ch=i, p_clear=0.0)
            bus.ctx = f"count: batch {batch}"
            await bus.write(a, v, gap=rng.randint(0, 2))
        await bus.idle(1)
        await bus.read_all([A_CNT + i for i in range(NCH)] + [A_GLOBAL_OPS])
        if batch % 3 == 2:
            m = rng.choice([0x01, 0x24, 0xC3, 0x7E, 0x00, 0x1FF00])
            bus.ctx = f"count: CLEAR {m:#x} after batch {batch} (CNT of mask cleared, GLOBAL_OPS kept, not counted)"
            await bus.read(A_GLOBAL_OPS)
            await bus.write(A_CLEAR, m, gap=1)
            await bus.read_all([A_GLOBAL_OPS] + [A_CNT + i for i in range(NCH)])
    # 只读地址与未定义地址的写不计数
    bus.ctx = "count: writes to read-only/undefined addresses are not counted"
    for a in [A_ID, A_GLOBAL_OPS, A_ACC + 1, A_CNT + 2, 0x30, 0x10010, 0x10018, 0x3FFFF, 0x08]:
        await bus.write(a, rng.getrandbits(64))
    await bus.idle(1)
    await bus.read_all([A_GLOBAL_OPS] + [A_CNT + i for i in range(NCH)])
    await bus.drain()
    assert bus.model.gops > 100 and bus.model.cnt[0] > 0, "count: bench check: too few counted writes"
    bus.log_latency("test_count")


# ======================================================================================================================
# REGMAP
# ======================================================================================================================
DEFINED = set([A_ID, A_GLOBAL_OPS, A_CLEAR] + list(range(0x10, 0x30)))


def undefined_addrs(rng):
    s = list(range(0x03, 0x10)) + list(range(0x30, 0x50)) + [0x3FFFF, 0x10010, 0x10000, 0x20000, 0x3FFE0, 0x3FFE8,
                                                             0x3FFF0, 0x3FFF8, 0x30020, 0x00100, 0x01020, 0x7F,
                                                             0x80, 0xFF, 0x2FFFF]
    for base in [A_ID, A_GLOBAL_OPS, A_CLEAR, A_ADD, A_ADD + 7, A_MAC, A_MAC + 7, A_ACC, A_ACC + 7, A_CNT, A_CNT + 7]:
        for k in range(6, 18):
            s.append(base | (1 << k))
    while len(s) < 260:
        a = rng.getrandbits(18)
        if a not in DEFINED:
            s.append(a)
    assert not (set(s) & DEFINED)
    return s


@cocotb.test()
async def test_regmap(dut):
    """地址表：ID 常数、ACC/CNT/GLOBAL_OPS 读当前值、只写与未定义地址读 0、写只读/未定义地址无效果、复位值 0、
    每读恰好一个 rvalid 且在 1023 周期内（含复位期间的读写被忽略、复位前后）。"""
    rng = random.Random(5005)
    bus = Bus(dut, 5005)
    Clock(dut.clk, 10, unit="ns").start()
    for s, v in (("rst_n", 1), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
        getattr(dut, s).value = v
    await bus.idle(2)
    # 复位期间的读写一律忽略（不产生 rvalid、不改状态）
    during = [("r", A_ID), ("w", A_ADD + 0, 0x55), ("r", A_ACC + 0), ("rw", A_ADD + 1, 7), ("w", A_MAC + 2, mac_word(-1, -1))]
    await bus.reset(cycles=12, during=during)

    # 释放后的第一个周期起接受访问：复位值
    bus.ctx = "regmap: reset values (first cycles after reset release)"
    await bus.read_all()
    await bus.read_all(sorted(TEMPT_ADDRS))
    await bus.drain()

    # 使状态非零
    bus.ctx = "regmap: populate"
    await populate(bus, rng, n=3)
    await bus.idle(2)
    bus.ctx = "regmap: every readable register with state non-zero"
    await bus.read_all()
    bus.ctx = "regmap: write-only addresses read 0 (CLEAR, ADD[i], MAC[i])"
    await bus.read_all(sorted(TEMPT_ADDRS))
    bus.ctx = "regmap: ID read repeatedly"
    await bus.read_all([A_ID] * 4)
    await bus.drain()

    # 未定义地址读 0（全 18 位译码：定义地址置一个高位后即为未定义）
    und = undefined_addrs(rng)
    for k in range(0, len(und), 32):
        bus.ctx = f"regmap: undefined addresses read 0 (chunk {k // 32})"
        await bus.read_all(und[k:k + 32])
        await bus.read_all([A_ACC + rng.randrange(NCH)])
    await bus.drain()

    # 写只读地址与未定义地址：不改变任何状态
    ro_targets = [A_ID, A_GLOBAL_OPS] + [A_ACC + i for i in range(NCH)] + [A_CNT + i for i in range(NCH)]
    alias_targets = []
    for base in [A_CLEAR, A_ADD, A_ADD + 5, A_MAC, A_MAC + 6, A_ACC + 1, A_CNT + 3]:
        for k in range(6, 18):
            alias_targets.append(base | (1 << k))
    targets = ro_targets + alias_targets + [0x03, 0x0F, 0x30, 0x37, 0x3FFFF, 0x10010, 0x10002] + und[-20:]
    for n, a in enumerate(targets):
        if (a & 0x3F) == A_CLEAR:
            v = rng.choice([0xFF, MASK64])
        elif (a & 0x3F) in range(A_MAC, A_MAC + NCH):
            v = mac_word(INT32_MIN, INT32_MIN)
        else:
            v = rng.getrandbits(64) | 1
        bus.ctx = f"regmap: write {v:#x} to read-only/undefined index {a:#07x} must change nothing"
        await bus.write(a, v, gap=1)
        if n % 4 == 3:
            await bus.read_all()
    await bus.idle(1)
    await bus.read_all()
    await bus.drain()

    # 每拍一个读：每读恰好一个 rvalid、按序（值各不相同，乱序即错）
    bus.ctx = "regmap: one read every cycle, mixed addresses"
    seq = [rng.choice(ALL_READ_ADDRS + sorted(TEMPT_ADDRS) + und[:40]) for _ in range(96)]
    await bus.read_all(seq)
    await bus.drain()

    # 非零状态下再次复位（复位期间的读写忽略），之后全部为 0，随后功能正常
    bus.ctx = "regmap: second reset with state non-zero"
    assert any(bus.model.acc) and bus.model.gops > 0
    await bus.reset(cycles=10, during=during)
    bus.ctx = "regmap: reset values after second reset"
    await bus.read_all()
    bus.ctx = "regmap: operation after second reset"
    await bus.write(A_ADD + 2, 0x1122334455667788)
    await bus.write(A_MAC + 6, mac_word(INT32_MIN, INT32_MAX), gap=1)
    await bus.read_all()
    await bus.drain()
    bus.log_latency("test_regmap")


# ======================================================================================================================
# B2B（spec 第 4 节：每拍写、零间隔读、读后写、读写同拍）
# ======================================================================================================================
def runs_of_writes(rng, n, p_clear=0.1):
    """n 个写，通道按连续段选取（同通道连写 1..8 次）。"""
    out = []
    while len(out) < n:
        ch = rng.randrange(NCH)
        for _ in range(rng.randint(1, 8)):
            out.append(rnd_write(rng, ch=ch, p_clear=p_clear))
    return out[:n]


@cocotb.test()
async def test_b2b__writes_every_cycle(dut):
    """每拍一个写（ADD/MAC/CLEAR 混合、同通道连写），之后读回全部 ACC、CNT、GLOBAL_OPS。"""
    rng = random.Random(6006)
    bus = await setup(dut, 6006)
    bursts = {
        "random mix, same-channel runs, 800 writes": runs_of_writes(rng, 800),
        "64 MAC INT32_MIN*INT32_MIN to channel 3 every cycle":
            [(A_MAC + 3, mac_word(INT32_MIN, INT32_MIN))] * 64,
        "ADD/MAC alternating on channel 6 every cycle":
            [(A_ADD + 6, rnd_u64(rng)) if k % 2 == 0 else (A_MAC + 6, mac_word(rnd_s32(rng), rnd_s32(rng)))
             for k in range(100)],
        "round robin over the 8 channels": [rnd_write(rng, ch=k % NCH, p_clear=0.0) for k in range(160)],
        "CLEAR every third cycle among ADD/MAC on one channel":
            [(A_CLEAR, 1 << 1) if k % 3 == 2 else (A_ADD + 1, rnd_u64(rng)) for k in range(60)],
        "random mix, 600 writes, CLEAR 20%": runs_of_writes(rng, 600, p_clear=0.2),
    }
    for name, writes in bursts.items():
        bus.ctx = f"b2b: burst '{name}' ({len(writes)} writes, one per cycle), read back from the next cycle"
        for a, v in writes:
            await bus.write(a, v)
        await bus.read_all()          # 紧接最后一个写的下一拍开始读
        await bus.drain(extra=8)
        await bus.read_all()
        await bus.drain(extra=8)
    assert bus.model.gops > 1500, "b2b: bench check: too few writes"
    bus.log_latency("test_b2b__writes_every_cycle")


@cocotb.test()
async def test_b2b__write_then_read(dut):
    """写在周期 t、读在 t+1（零间隔）必须看到该写：MAC 后紧跟读同通道 ACC 与 CNT、读 GLOBAL_OPS 等。"""
    rng = random.Random(7007)
    bus = await setup(dut, 7007)
    edge_ops = [mac_word(INT32_MIN, INT32_MIN), mac_word(INT32_MIN, INT32_MAX), mac_word(-1, -1)]
    for i in range(NCH):
        for target in (A_ACC + i, A_CNT + i, A_GLOBAL_OPS):
            for kind in ("ADD", "MAC", "CLEAR"):
                if kind == "ADD":
                    a, v = A_ADD + i, rnd_u64(rng)
                elif kind == "MAC":
                    a, v = A_MAC + i, rng.choice(edge_ops + [mac_word(rnd_s32(rng), rnd_s32(rng))])
                else:
                    a, v = A_CLEAR, (1 << i) | rng.getrandbits(8)
                bus.ctx = f"b2b: {kind} write to channel {i} in cycle t, read {reg_name(target)} in cycle t+1"
                await bus.write(a, v)
                await bus.read(target)
                await bus.idle(rng.randint(0, 2))
                # 再写一次使状态非零（CLEAR 之后）
                await bus.write(A_MAC + i, mac_word(rnd_s32(rng) | 1, rnd_s32(rng) | 1))
                await bus.idle(1)
    # MAC 后紧跟连续读 ACC、CNT、GLOBAL_OPS（t+1、t+2、t+3）
    for i in range(NCH):
        bus.ctx = f"b2b: MAC[{i}] at t, reads ACC[{i}], CNT[{i}], GLOBAL_OPS at t+1..t+3"
        await bus.write(A_MAC + i, mac_word(INT32_MIN, INT32_MIN))
        await bus.read_all([A_ACC + i, A_CNT + i, A_GLOBAL_OPS])
        bus.ctx = f"b2b: two writes to channel {i} at t, t+1, read ACC/CNT at t+2"
        await bus.write(A_ADD + i, rnd_u64(rng))
        await bus.write(A_MAC + i, mac_word(rnd_s32(rng), rnd_s32(rng)))
        await bus.read_all([A_ACC + i, A_CNT + i])
    # 写、读每拍交替（W R W R ...），读刚写的通道
    bus.ctx = "b2b: W R alternating every cycle, reads of the channel just written"
    for k in range(240):
        i = rng.randrange(NCH)
        a, v = rnd_write(rng, ch=i, p_clear=0.15)
        await bus.write(a, v)
        await bus.read(rng.choice([A_ACC + i, A_CNT + i, A_GLOBAL_OPS]))
    await bus.drain()
    bus.log_latency("test_b2b__write_then_read")


@cocotb.test()
async def test_b2b__read_then_write(dut):
    """读在周期 t、写在 t+1 起：该读读出旧值。"""
    rng = random.Random(8008)
    bus = await setup(dut, 8008)
    await populate(bus, rng, n=2)
    await bus.idle(2)
    for i in range(NCH):
        for target in (A_ACC + i, A_CNT + i, A_GLOBAL_OPS):
            for kind in ("ADD", "MAC", "CLEAR"):
                if kind == "ADD":
                    a, v = A_ADD + i, rnd_u64(rng) | 1
                elif kind == "MAC":
                    a, v = A_MAC + i, mac_word(INT32_MIN, rng.choice([INT32_MIN, INT32_MAX, -1]))
                else:
                    a, v = A_CLEAR, 1 << i
                bus.ctx = f"b2b: read {reg_name(target)} in cycle t, {kind} write to channel {i} in cycle t+1 (old value)"
                await bus.read(target)
                await bus.write(a, v)
                await bus.idle(rng.randint(0, 2))
                await bus.write(A_ADD + i, rnd_u64(rng) | 1)       # 状态非零
                await bus.idle(1)
    # 一个读后紧跟 20 个每拍写，该读一个也不能看到
    for i in range(NCH):
        bus.ctx = f"b2b: read ACC[{i}] then 20 writes every cycle to channel {i}"
        await bus.read(A_ACC + i)
        for _ in range(20):
            a, v = rnd_write(rng, ch=i, p_clear=0.0)
            await bus.write(a, v)
        bus.ctx = f"b2b: read GLOBAL_OPS then 20 writes every cycle"
        await bus.read(A_GLOBAL_OPS)
        for _ in range(20):
            a, v = rnd_write(rng, p_clear=0.1)
            await bus.write(a, v)
        await bus.read_all([A_ACC + i, A_CNT + i, A_GLOBAL_OPS])
    # R W R W ... 交替，从读开始
    bus.ctx = "b2b: R W alternating every cycle starting with a read"
    for k in range(240):
        i = rng.randrange(NCH)
        await bus.read(rng.choice([A_ACC + i, A_CNT + i, A_GLOBAL_OPS]))
        a, v = rnd_write(rng, ch=i, p_clear=0.15)
        await bus.write(a, v)
    await bus.read_all()
    await bus.drain()
    bus.log_latency("test_b2b__read_then_write")


@cocotb.test()
async def test_b2b__same_cycle(dut):
    """读写同拍（spec 第 4 节第 5 条）：两者都被接受，写排在读之前；写只写地址生效且读 0，
    写只读/未定义地址无效果且读出该地址的值。"""
    rng = random.Random(9009)
    bus = await setup(dut, 9009)
    await populate(bus, rng, n=2)
    await bus.idle(2)
    for i in range(NCH):
        bus.ctx = f"b2b: same-cycle read+write ADD[{i}] (reads 0, write takes effect)"
        await bus.rw(A_ADD + i, rnd_u64(rng) | 1)
        await bus.read_all([A_ACC + i, A_CNT + i, A_GLOBAL_OPS])
        bus.ctx = f"b2b: same-cycle read+write MAC[{i}]"
        await bus.rw(A_MAC + i, mac_word(INT32_MIN, INT32_MIN))
        await bus.read_all([A_ACC + i, A_CNT + i])
        bus.ctx = f"b2b: same-cycle read+write ACC[{i}] (reads current ACC, no effect)"
        await bus.rw(A_ACC + i, rnd_u64(rng))
        await bus.read(A_ACC + i)
        bus.ctx = f"b2b: same-cycle read+write CNT[{i}] (reads current CNT, no effect)"
        await bus.rw(A_CNT + i, rnd_u64(rng))
        await bus.read_all([A_CNT + i, A_ACC + i])
        bus.ctx = f"b2b: write ADD[{i}] at t, same-cycle read+write ACC[{i}] at t+1 (sees the write)"
        await bus.write(A_ADD + i, rnd_u64(rng))
        await bus.rw(A_ACC + i, rnd_u64(rng))
        bus.ctx = f"b2b: write MAC[{i}] at t, same-cycle read+write CNT[{i}] at t+1"
        await bus.write(A_MAC + i, mac_word(rnd_s32(rng), rnd_s32(rng)))
        await bus.rw(A_CNT + i, rnd_u64(rng))
        await bus.idle(2)
    bus.ctx = "b2b: same-cycle read+write GLOBAL_OPS / ID / undefined (read value, no effect)"
    for a in [A_GLOBAL_OPS, A_ID, 0x30, 0x10010, 0x3FFFF, 0x10002]:
        await bus.rw(a, MASK64)
        await bus.read_all([A_GLOBAL_OPS, A_ACC + 0, A_CNT + 0])
    bus.ctx = "b2b: same-cycle read+write CLEAR (reads 0, clear takes effect)"
    await bus.rw(A_CLEAR, 0x5A)
    await bus.read_all()
    await populate(bus, rng, n=1)
    bus.ctx = "b2b: same-cycle read+write every cycle, mixed addresses"
    pool = [A_CLEAR] + list(range(0x10, 0x30)) + [A_ID, A_GLOBAL_OPS, 0x30, 0x10010]
    for _ in range(200):
        a = rng.choice(pool)
        if a == A_CLEAR:
            v = rng.getrandbits(8)
        elif A_MAC <= a < A_MAC + NCH:
            v = mac_word(rnd_s32(rng), rnd_s32(rng))
        else:
            v = rnd_u64(rng)
        await bus.rw(a, v)
    await bus.read_all()
    await bus.drain()
    bus.log_latency("test_b2b__same_cycle")


@cocotb.test()
async def test_b2b__random_mixed(dut):
    """随机逐拍混合：写、读、读写同拍、偶有空闲，读偏向刚写的通道；每个读都按快照语义比对。"""
    rng = random.Random(10010)
    bus = await setup(dut, 10010)
    last = 0
    for k in range(5000):
        r = rng.random()
        if r < 0.40:
            last = rng.randrange(NCH) if rng.random() < 0.3 else last
            a, v = rnd_write(rng, ch=last, p_clear=0.08)
            bus.ctx = f"b2b: random mixed cycle {k} (write)"
            await bus.write(a, v)
        elif r < 0.80:
            if rng.random() < 0.7:
                a = rng.choice([A_ACC + last, A_CNT + last, A_GLOBAL_OPS])
            else:
                a = rng.choice(ALL_READ_ADDRS + [A_CLEAR, A_ADD + last, 0x30])
            bus.ctx = f"b2b: random mixed cycle {k} (read)"
            await bus.read(a)
        elif r < 0.88:
            a, v = rnd_write(rng, ch=last, p_clear=0.1)
            if rng.random() < 0.4:
                a = rng.choice([A_ACC + last, A_CNT + last, A_GLOBAL_OPS])
            bus.ctx = f"b2b: random mixed cycle {k} (same-cycle read+write)"
            await bus.rw(a, v)
        else:
            await bus.idle(1)
    await bus.read_all()
    await bus.drain()
    assert bus.reads_done > 1500, "b2b: bench check: too few reads answered"
    bus.log_latency("test_b2b__random_mixed")
