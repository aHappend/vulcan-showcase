"""顶层 uart_frame 测试：DIV_REG、RX_BUF、FRAME、FERR、LOOPBACK、REF。

按合同和 spec/architecture.md §7–§9 写，不读 RTL。只驱动顶层端口（寄存器总线）；DIV_REG 和 LOOPBACK
只读观察 u_core.txd / u_core.rxd（spec §1 写死的层次名）。期望值来自 tests/uart_ref.py（参考模型），
定向用例另有手算的期望，二者先互相核对。
"""
import math
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer, with_timeout
from cocotb.utils import get_sim_time

try:
    from cocotb.triggers import SimTimeoutError
except ImportError:  # pragma: no cover
    from cocotb.result import SimTimeoutError

import uart_ref as ref

# 寄存器索引（spec §7.2）
ID, CTRL, DIV, STATUS, TX_LEVEL, RX_LEVEL, TX_DATA, RX_DATA, WAIT = 0, 1, 2, 3, 4, 5, 6, 7, 8
GOOD, BAD, FERR, OVF, TXDROP, CNT_CLEAR = 0x10, 0x11, 0x12, 0x13, 0x14, 0x18
ID_VALUE = 0x5546_524D_0000_0002
EMPTY = 0x8000_0000
CNT_REGS = {"good": GOOD, "bad": BAD, "ferr": FERR, "ovf": OVF, "txdrop": TXDROP}
M64 = (1 << 64) - 1


def now_ns():
    return int(round(get_sim_time(unit="ns")))


class Bus:
    """softreg 寄存器总线主机：一次一个访问；输入在 clk 上升沿后驱动，下一沿被采样。"""

    def __init__(self, dut):
        self.dut = dut
        self.clk = dut.clk

    async def write(self, addr, data):
        d = self.dut
        await RisingEdge(self.clk)
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data & M64
        await RisingEdge(self.clk)
        d.reg_write.value = 0

    async def write_burst(self, addr, datas):
        """每拍一个写（spec：连续每拍都可以有访问）。"""
        d = self.dut
        if not datas:
            return
        await RisingEdge(self.clk)
        for v in datas:
            d.reg_write.value = 1
            d.reg_addr.value = addr
            d.reg_wdata.value = v & M64
            await RisingEdge(self.clk)
        d.reg_write.value = 0

    async def read(self, addr, limit=1023):
        """读一个寄存器；limit 拍内没有 reg_rvalid 就判失败（softreg 的 1023 拍）。"""
        d = self.dut
        await RisingEdge(self.clk)
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await RisingEdge(self.clk)
        d.reg_read.value = 0
        t0 = now_ns()
        try:
            await with_timeout(RisingEdge(d.reg_rvalid), 10 * (limit + 2), "ns")
        except SimTimeoutError:
            raise AssertionError(f"读寄存器 {addr:#x}（{t0} ns 发出）：{limit} 拍内没有 reg_rvalid 应答")
        await ReadOnly()
        v = int(d.reg_rdata.value)
        return v

    async def wait_idle(self, max_cycles, what=""):
        """反复读 WAIT 直到 bit0 = 1（ALL_IDLE）；最多 ⌈max_cycles/960⌉+4 次。"""
        n = math.ceil(max_cycles / 960) + 4
        for i in range(n):
            v = await self.read(WAIT, limit=1000)
            assert v & ~1 == 0, f"WAIT 读出 {v:#x}，除 bit0 外应为 0"
            if v & 1:
                return i + 1
        raise AssertionError(f"{what}：读 WAIT {n} 次（约 {max_cycles} 拍）仍不空闲（bit0=0）")

    async def counters(self):
        out = {}
        for k, a in CNT_REGS.items():
            v = await self.read(a)
            assert v >> 32 == 0, f"计数 {k}（{a:#x}）高 32 位不为 0：{v:#x}"
            out[k] = v
        return out


async def setup(dut):
    r = now_ns() % 10                 # 上一个测试可能停在任意时刻：让上升沿落在 10 ns 的整数倍上
    if r:
        await Timer(10 - r, unit="ns")
    Clock(dut.clk, 10, unit="ns").start()
    dut.rst_n.value = 1
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    await Timer(25, unit="ns")
    dut.rst_n.value = 0
    await Timer(60, unit="ns")
    dut.rst_n.value = 1
    await Timer(50, unit="ns")
    return Bus(dut)


class EdgeRec:
    def __init__(self, sig):
        self.sig = sig
        self.ev = []
        self.task = cocotb.start_soon(self._run())

    async def _run(self):
        while True:
            await self.sig.value_change
            self.ev.append((now_ns(), int(self.sig.value)))

    def take(self):
        e, self.ev = self.ev, []
        return e


def decode_line(ev, D, init=1):
    """把记录的跳变 [(t_ns, 电平)] 按 8N1 解码：从下降沿起，每位中点取值。返回 [(byte, stop)]。"""
    def level(t):
        lv = init
        for tt, v in ev:
            if tt <= t:
                lv = v
            else:
                break
        return lv

    out = []
    busy_until = -1
    for t, v in ev:
        if v != 0 or t <= busy_until:
            continue
        bits = [level(t + int((k + 0.5) * 10 * D)) for k in range(10)]
        if bits[0] != 0:
            continue
        out.append((sum(bits[1 + i] << i for i in range(8)), bits[9]))
        busy_until = t + int(9.5 * 10 * D)
    return out


async def send(bus, items, D, what):
    """把 [(byte, inj)] 写进 TX_DATA（每拍一个，≤1024），再等 WAIT 空闲。"""
    assert len(items) <= 1024
    await bus.write_burst(TX_DATA, [ref.tx_data_word(b, f) for b, f in items])
    await bus.wait_idle(ref.char_cycles(items, D) + 200, what)


async def drain(bus, n_max=1100, idx=RX_DATA):
    """读 RX_DATA 直到空。返回 [{ferr,byte}]。"""
    out = []
    for _ in range(n_max + 1):
        v = await bus.read(idx)
        if v == EMPTY:
            return out
        assert v & ~0x1FF == 0, f"RX_DATA 读出 {v:#x}：非空时只有 [8:0]，[31] 应为 0"
        out.append(v)
    raise AssertionError(f"RX_DATA 读了 {n_max + 1} 次仍未读到空（0x80000000）")


def cmp_bytes(what, got, want):
    for i, (g, w) in enumerate(zip(got, want)):
        assert g == w, f"{what}：接收缓冲第 {i} 个读出 {g:#05x}，期望 {w:#05x}（{{FERR,byte}}）"
    assert len(got) == len(want), (f"{what}：接收缓冲读出 {len(got)} 个，期望 {len(want)} 个"
                                   + (f"；多出 {got[len(want)]:#05x}" if len(got) > len(want) else
                                      f"；缺 {want[len(got)]:#05x} 起"))


async def config(bus, loopback, D):
    await bus.write(CTRL, 1 if loopback else 0)
    await bus.write(DIV, D)


# ============================================================ DIV_REG

@cocotb.test()
async def test_div_reg(dut):
    """DIV_REG：经总线写 DIV 后 u_core.txd 每位恰好 d 拍；中途改 DIV 下一字符生效；复位值和寄存器行为。"""
    bus = await setup(dut)

    # 复位值（spec §7.2、§8）
    rv = {ID: ID_VALUE, CTRL: 0, DIV: 868, STATUS: 0x6D, TX_LEVEL: 0, RX_LEVEL: 0, TX_DATA: 0,
          RX_DATA: EMPTY, 0x08000: EMPTY, 0x0FFFF: EMPTY, GOOD: 0, BAD: 0, FERR: 0, OVF: 0, TXDROP: 0, CNT_CLEAR: 0}
    for a, w in rv.items():
        v = await bus.read(a)
        assert v == w, f"复位后读寄存器 {a:#x} = {v:#x}，期望 {w:#x}"
    v = await bus.read(WAIT)
    assert v == 1, f"复位后（全空闲）读 WAIT = {v:#x}，期望 0x1"
    undef = [0x09, 0x0A, 0x0F, 0x15, 0x17, 0x19, 0x7FFF, 0x10000, 0x20007, 0x3FFFF]
    for a in undef:
        v = await bus.read(a)
        assert v == 0, f"未定义地址 {a:#x} 读出 {v:#x}，期望 0"
    # 写未定义地址和只读寄存器：没有效果
    for a in undef + [ID, STATUS, TX_LEVEL, RX_LEVEL, RX_DATA, GOOD, BAD, FERR, OVF, TXDROP, 0x08005]:
        await bus.write(a, 0xFFFF_FFFF_FFFF_FFFF)
    for a in undef:
        v = await bus.read(a)
        assert v == 0, f"写 0xFFFF... 后未定义地址 {a:#x} 读出 {v:#x}，期望 0"
    for a, w in rv.items():
        v = await bus.read(a)
        assert v == w, f"写未定义/只读地址后读寄存器 {a:#x} = {v:#x}，期望仍为 {w:#x}"

    rec = EdgeRec(dut.u_core.txd)

    async def measure(d_expect, what, nbytes=2):
        """发 nbytes 个 0x55（每位边界都有跳变），检查所有间隔都是 d_expect 拍。"""
        rec.take()
        await bus.write_burst(TX_DATA, [0x55] * nbytes)
        await bus.wait_idle(10 * d_expect * nbytes + 200, what)
        ev = rec.take()
        n_exp = 10 * nbytes
        assert len(ev) == n_exp, f"[{what}] u_core.txd 跳变 {len(ev)} 次，期望 {n_exp} 次（{nbytes} 个 0x55）"
        for i in range(1, len(ev)):
            dt = ev[i][0] - ev[i - 1][0]
            assert dt == 10 * d_expect, (
                f"[{what}] u_core.txd 第 {i - 1}→{i} 个跳变相隔 {dt / 10:g} 拍，期望 {d_expect} 拍（字符 {(i - 1) // 10}）")
        assert ev[0][1] == 0, f"[{what}] 第一个跳变应是起始位的下降沿"
        dut._log.info(f"[{what}] {len(ev)} 个跳变，每位 {d_expect} 拍")

    # 复位值 868
    await measure(868, "复位值 DIV=868")
    for d, wd in ((16, 16), (100, 100), (868, 868), (0x1234, 0xABCD_0000_0000_1234), (0x0111, 0x0111),
                  (65535, 0xFFFF)):
        await bus.write(DIV, wd)
        v = await bus.read(DIV)
        assert v == d, f"写 DIV {wd:#x} 后读出 {v:#x}，期望 {d:#x}（[15:0]，高位忽略）"
        await measure(d, f"DIV={d}", 2 if d < 65535 else 2)
    # 小于 16 钳到 16（R-DIV）
    for wd in (0, 1, 5, 15):
        await bus.write(DIV, wd)
        v = await bus.read(DIV)
        assert v == 16, f"写 DIV {wd} 后读出 {v}，期望 16（小于 16 钳到 16）"
    await measure(16, "写 15 钳到 16", 1)
    await bus.write(DIV, 17)
    assert await bus.read(DIV) == 17, "写 DIV 17 后读出应为 17"
    await measure(17, "DIV=17", 1)

    # 字符发到一半改 DIV：正在发的不变，下一个按新值
    await bus.write(DIV, 100)
    rec.take()
    await bus.write_burst(TX_DATA, [0x55, 0x55, 0x55])
    await Timer(10 * 350, unit="ns")          # 第 0 个字符的第 3 位左右
    await bus.write(DIV, 200)
    await Timer(10 * (1000 - 350 + 500), unit="ns")   # 第 1 个字符中途
    await bus.write(DIV, 50)
    await bus.wait_idle(10 * (100 + 200 + 50) + 500, "中途改 DIV")
    ev = rec.take()
    want = [100] * 10 + [200] * 10 + [50] * 9
    assert len(ev) == 30, f"[中途改 DIV] u_core.txd 跳变 {len(ev)} 次，期望 30 次"
    for i in range(1, 30):
        dt = (ev[i][0] - ev[i - 1][0]) / 10
        assert dt == want[i - 1], (f"[中途改 DIV] 第 {i - 1}→{i} 个跳变相隔 {dt:g} 拍，期望 {want[i - 1]}"
                                   f"（字符 0 在 DIV=100 下发，字符 1 发送中写 200 只影响字符 1 之后……）")
    v = await bus.read(DIV)
    assert v == 50, f"最后读 DIV = {v}，期望 50"
    rec.task.cancel()


# ============================================================ RX_BUF

@cocotb.test()
async def test_rx_buf(dut):
    """RX_BUF：1024 字节接收缓冲，按到达顺序读出（帧错字节也存），满了丢、溢出计数加 1；顺带 TX 满丢字节和 CNT_CLEAR。"""
    bus = await setup(dut)
    rng = random.Random(0xB0F)
    D = 16
    await config(bus, True, D)

    # a. 40 个字节（含注入帧错的），等空闲后按顺序读出，三种 RX_DATA 索引（0x07、别名 0x08000、0x0FFFF）
    items = [(rng.randrange(256), 1 if rng.random() < 0.25 else 0) for _ in range(40)]
    items[3] = (0x7E, 1)
    c0 = await bus.counters()
    await send(bus, items, D, "40 字节")
    lvl = await bus.read(RX_LEVEL)
    assert lvl == 40, f"收 40 个字节后 RX_LEVEL = {lvl}，期望 40"
    st = await bus.read(STATUS)
    assert st & 0x18 == 0, f"缓冲有 40 字节时 STATUS = {st:#x}：RX_EMPTY(bit3)、RX_FULL(bit4) 应为 0"
    got = []
    for i in range(40):
        idx = (RX_DATA, 0x08000, 0x0FFFF, 0x0ABCD)[i % 4]
        v = await bus.read(idx)
        got.append(v)
        if i in (0, 16, 38):
            lvl = await bus.read(RX_LEVEL)
            assert lvl == 39 - i, f"弹出 {i + 1} 个后 RX_LEVEL = {lvl}，期望 {39 - i}"
    cmp_bytes("40 字节", got, [ref.tx_data_word(b, f) for b, f in items])
    v = await bus.read(RX_DATA)
    assert v == EMPTY, f"读空后 RX_DATA = {v:#x}，期望 0x80000000"
    lvl = await bus.read(RX_LEVEL)
    assert lvl == 0, f"读空后 RX_LEVEL = {lvl}，期望 0"
    st = await bus.read(STATUS)
    assert st & 0x18 == 0x08, f"读空后 STATUS = {st:#x}，RX_EMPTY(bit3) 应为 1"
    c1 = await bus.counters()
    nf = sum(f for _, f in items)
    assert c1["ferr"] - c0["ferr"] == nf, f"FERR_CNT 增 {c1['ferr'] - c0['ferr']}，期望 {nf}"
    assert c1["ovf"] == c0["ovf"], "40 字节不应溢出"

    # b. 边收边读：写 60 个字节后立刻开始读，读到空就再读，直到读够 60 个
    items = [(rng.randrange(256), 0) for _ in range(60)]
    await bus.write_burst(TX_DATA, [b for b, _ in items])
    got = []
    for _ in range(60 * 200):
        v = await bus.read(RX_DATA)
        if v != EMPTY:
            got.append(v)
            if len(got) == 60:
                break
    cmp_bytes("边收边读", got, [b for b, _ in items])
    await bus.wait_idle(2000, "边收边读后")
    assert await bus.read(RX_DATA) == EMPTY, "边收边读 60 个后缓冲应为空"

    # c. 正好满 1024：RX_FULL，无溢出；再来 7 个：溢出 7，内容是前 1024 个
    items = [(rng.randrange(256), 1 if rng.random() < 0.05 else 0) for _ in range(1024)]
    c0 = await bus.counters()
    await send(bus, items, D, "1024 字节")
    lvl = await bus.read(RX_LEVEL)
    assert lvl == 1024, f"收 1024 个字节后 RX_LEVEL = {lvl}，期望 1024"
    st = await bus.read(STATUS)
    assert st & 0x18 == 0x10, f"缓冲正好满时 STATUS = {st:#x}，RX_FULL(bit4) 应为 1、RX_EMPTY(bit3) 应为 0"
    c1 = await bus.counters()
    assert c1["ovf"] == c0["ovf"], f"正好 1024 个时 OVF_CNT 增了 {c1['ovf'] - c0['ovf']}，期望 0"
    extra = [(rng.randrange(256), 0) for _ in range(7)]
    await send(bus, extra, D, "满后 7 字节")
    lvl = await bus.read(RX_LEVEL)
    assert lvl == 1024, f"满后再来 7 个，RX_LEVEL = {lvl}，期望 1024"
    c2 = await bus.counters()
    assert c2["ovf"] - c1["ovf"] == 7, f"满后再来 7 个，OVF_CNT 增 {c2['ovf'] - c1['ovf']}，期望 7"
    got = await drain(bus)
    cmp_bytes("满后读出", got, [ref.tx_data_word(b, f) for b, f in items])
    lvl = await bus.read(RX_LEVEL)
    assert lvl == 0, f"读空 1024 个后 RX_LEVEL = {lvl}，期望 0"
    st = await bus.read(STATUS)
    assert st & 0x18 == 0x08, f"读空后 STATUS = {st:#x}，RX_EMPTY 应为 1、RX_FULL 应为 0"
    items = [(0xA5, 0), (0x5A, 1), (0x00, 0)]
    await send(bus, items, D, "读空后 3 字节")
    got = await drain(bus)
    cmp_bytes("读空后再收", got, [ref.tx_data_word(b, f) for b, f in items])

    # d. 发送缓冲满（合同假设、spec T-1/T-1b）：DIV=65535 下每拍写 1030 个，收下 1025 个，丢 5 个
    await bus.write(DIV, 65535)
    c0 = await bus.counters()
    items = [(rng.randrange(256), 0) for _ in range(1030)]
    await bus.write_burst(TX_DATA, [b for b, _ in items])
    tl = await bus.read(TX_LEVEL)
    assert tl == 1024, f"空闲时每拍写 1030 个后 TX_LEVEL = {tl}，期望 1024（1 个在发送，不占缓冲）"
    st = await bus.read(STATUS)
    assert st & 0x07 == 0x02, f"发送缓冲满时 STATUS = {st:#x}：TX_FULL(bit1)=1、TX_EMPTY(bit0)=0、TX_IDLE(bit2)=0"
    c1 = await bus.counters()
    assert c1["txdrop"] - c0["txdrop"] == 5, f"TXDROP_CNT 增 {c1['txdrop'] - c0['txdrop']}，期望 5"
    await bus.write(DIV, 16)                 # 第 0 个字符仍按 65535 发完，之后的按 16
    await Timer(10 * (65535 * 10 + 160 * 100), unit="ns")   # 第 0 个发完、又发了约 100 个
    tl = await bus.read(TX_LEVEL)
    assert 1024 - 110 <= tl <= 1024 - 90, f"排空途中 TX_LEVEL = {tl}，期望约 {1024 - 100}（每 160 拍出队一个）"
    await bus.wait_idle(10 * 65535 + 1024 * 160 + 2000, "发送缓冲排空")
    st = await bus.read(STATUS)
    assert st & 0x07 == 0x05, f"发送缓冲排空后 STATUS = {st:#x}：TX_EMPTY、TX_IDLE 应为 1，TX_FULL 为 0"
    lvl = await bus.read(RX_LEVEL)
    assert lvl == 1024, f"收下 1025 个字节后 RX_LEVEL = {lvl}，期望 1024"
    c2 = await bus.counters()
    assert c2["ovf"] - c1["ovf"] == 1, f"发出 1025 个字节、接收缓冲 1024，OVF_CNT 增 {c2['ovf'] - c1['ovf']}，期望 1"
    got = await drain(bus)
    cmp_bytes("发送缓冲满后读出", got, [b for b, _ in items[:1024]])

    # e. CNT_CLEAR：先让五个计数都非 0（先发一个帧错字节，让解析器回到 HUNT）
    await send(bus, [(0x00, 1)], D, "解析器回 HUNT")
    pay = [1, 2, 3]
    fr = ref.good_frame(pay)
    badf = list(fr)
    badf[-1] ^= 1
    await send(bus, [(b, 0) for b in fr + badf] + [(0x33, 1)], D, "计数准备")
    await drain(bus)
    c = await bus.counters()
    assert all(c[k] != 0 for k in c), f"CNT_CLEAR 之前五个计数应都非 0：{c}"
    await bus.write(CNT_CLEAR, 0)
    await bus.write(CNT_CLEAR, 0xFFFF_FFFF_FFFF_FFFE)
    c2 = await bus.counters()
    assert c2 == c, f"写 CNT_CLEAR bit0=0 后计数变了：{c} → {c2}"
    await bus.write(CNT_CLEAR, 1)
    c3 = await bus.counters()
    assert all(v == 0 for v in c3.values()), f"写 CNT_CLEAR bit0=1 后计数应全 0：{c3}"
    await send(bus, [(b, 0) for b in fr] + [(0x44, 1)], D, "清零后")
    await drain(bus)
    c4 = await bus.counters()
    assert c4 == {"good": 1, "bad": 0, "ferr": 1, "ovf": 0, "txdrop": 0}, f"清零后收一好帧一帧错：{c4}"


# ============================================================ FRAME / FERR 公共

async def run_case(bus, model, name, items, D, want=None, stats=None):
    """发 items，比计数增量（模型的，和手算的 want）与缓冲内容。"""
    m0 = model.counters()
    model.receive_all(items)
    m1 = model.counters()
    md = {k: m1[k] - m0[k] for k in m1}
    if want is not None:
        for k, v in want.items():
            assert md[k] == v, f"bench：[{name}] 参考模型给 {k} 增 {md[k]}，手算 {v}（模型或用例错）"
    c0 = await bus.counters()
    await send(bus, items, D, name)
    got = await drain(bus)
    exp = [model.pop() for _ in range(len(model.buf))]
    cmp_bytes(name, got, exp)
    c1 = await bus.counters()
    hd = {k: (c1[k] - c0[k]) & 0xFFFFFFFF for k in c1}
    for k in ("good", "bad", "ferr", "ovf"):
        assert hd[k] == md[k], f"[{name}] {k} 计数增 {hd[k]}，期望 {md[k]}（全部增量：实际 {hd}，期望 {md}）"
    assert hd["txdrop"] == 0, f"[{name}] TXDROP_CNT 增 {hd['txdrop']}，期望 0"


def items_of(bs, inj=()):
    return [(b, 1 if i in inj else 0) for i, b in enumerate(bs)]


def no7e(rng, n):
    return [b if b != 0x7E else 0x11 for b in (rng.randrange(256) for _ in range(n))]


def safe_frame(rng, n):
    """负载和 CRC 里都没有 0x7E 的好帧（帧被作废或判坏后，剩下的字节在 HUNT 里不会起出假帧）。"""
    while True:
        f = ref.good_frame(no7e(rng, n))
        if 0x7E not in f[1:]:
            return f


@cocotb.test()
async def test_frame(dut):
    """FRAME：0x7E、长度 1..64、负载、CRC-16/CCITT-FALSE 高字节在前；好帧/坏帧计数（spec §6）。"""
    bus = await setup(dut)
    D = 16
    await config(bus, True, D)
    model = ref.RxModel()
    rng = random.Random(0xF4A)
    assert ref.crc16(b"123456789") == 0x29B1

    # 检验值帧：负载 "123456789"，CRC 0x29B1（手写，不靠模型的 CRC）
    await run_case(bus, model, "123456789", items_of([0x7E, 9] + list(b"123456789") + [0x29, 0xB1]), D,
                   {"good": 1, "bad": 0})
    await run_case(bus, model, "123456789 CRC 低字节错", items_of([0x7E, 9] + list(b"123456789") + [0x29, 0xB0]), D,
                   {"good": 0, "bad": 1})
    await run_case(bus, model, "123456789 CRC 高低颠倒", items_of([0x7E, 9] + list(b"123456789") + [0xB1, 0x29]), D,
                   {"good": 0, "bad": 1})
    await run_case(bus, model, "CRC 高字节错", items_of([0x7E, 9] + list(b"123456789") + [0x28, 0xB1]), D,
                   {"good": 0, "bad": 1})
    # 长度边界 1、64（好），0、65（坏，负载和 CRC 都按长度 65 算对，规则错的设计会算成好帧）
    await run_case(bus, model, "L=1", items_of(safe_frame(rng, 1)), D, {"good": 1, "bad": 0})
    await run_case(bus, model, "L=64", items_of(safe_frame(rng, 64)), D, {"good": 1, "bad": 0})
    f65 = safe_frame(rng, 65)
    assert f65[1] == 65
    await run_case(bus, model, "L=65 CRC 对", items_of(f65), D, {"good": 0, "bad": 1})
    f0 = safe_frame(rng, 5)
    await run_case(bus, model, "L=0 后跟负载", items_of([0x7E, 0x00] + f0[2:]), D, {"good": 0, "bad": 1})
    await run_case(bus, model, "L=0 后紧跟好帧", items_of([0x7E, 0x00] + safe_frame(rng, 3)), D, {"good": 1, "bad": 1})
    fA = safe_frame(rng, 3)
    await run_case(bus, model, "L=0x7E 不当帧头", items_of([0x7E, 0x7E] + fA[1:]), D, {"good": 0, "bad": 1})
    await run_case(bus, model, "L=0xFF", items_of([0x7E, 0xFF] + safe_frame(rng, 4)[2:]), D, {"good": 0, "bad": 1})
    await run_case(bus, model, "L=0x80", items_of([0x7E, 0x80] + safe_frame(rng, 4)[2:]), D, {"good": 0, "bad": 1})
    # 负载里的 0x7E 只是数据；CRC 字节是 0x7E 也一样
    await run_case(bus, model, "负载含 0x7E", items_of(ref.good_frame([0x7E, 0x01, 0x7E, 0x7E, 0x02])), D,
                   {"good": 1, "bad": 0})
    await run_case(bus, model, "负载全 0x7E", items_of(ref.good_frame([0x7E] * 7)), D, {"good": 1, "bad": 0})
    for pos in (0, 1):
        while True:
            pl = no7e(rng, rng.randint(2, 10))
            c = ref.crc16(pl)
            if ((c >> 8) if pos == 0 else (c & 0xFF)) == 0x7E:
                break
        await run_case(bus, model, f"CRC {'高' if pos == 0 else '低'}字节为 0x7E", items_of(ref.good_frame(pl)), D,
                       {"good": 1, "bad": 0})
    # 帧间杂字节忽略；三帧背靠背
    await run_case(bus, model, "杂字节后好帧", items_of([0x00, 0x7D, 0xFF, 0x41, 0x5E] + safe_frame(rng, 6)), D,
                   {"good": 1, "bad": 0})
    await run_case(bus, model, "三帧背靠背", items_of(safe_frame(rng, 2) + safe_frame(rng, 40) + safe_frame(rng, 1)), D,
                   {"good": 3, "bad": 0})
    # 长度与负载不符：L=10、实际 5 个负载，吞掉后面一帧的开头（无转义、无超时）
    pa = no7e(rng, 5)
    ca = ref.crc16(pa)
    fb = safe_frame(rng, 3)
    seq = [0x7E, 10] + pa + [ca >> 8, ca & 0xFF] + fb
    # 手算：PAY 取 pa(5)+CRC(2)+7E,03,x 共 10 个；CRC_HI=y，CRC_LO=z → 坏；剩下 CRC 两字节无 0x7E，忽略
    exp_crc = ref.crc16(pa + [ca >> 8, ca & 0xFF, 0x7E, 3, fb[2]])
    assert exp_crc != ((fb[3] << 8) | fb[4]), "bench: 选到 CRC 巧合相等的用例"
    await run_case(bus, model, "L=10 实际 5", items_of(seq), D, {"good": 0, "bad": 1})
    await run_case(bus, model, "不符之后好帧", items_of(safe_frame(rng, 8)), D, {"good": 1, "bad": 0})
    # 实际负载比 L 多：L=3、实际 6
    pc = no7e(rng, 6)
    cc = ref.crc16(pc)
    await run_case(bus, model, "L=3 实际 6", items_of([0x7E, 3] + pc + [cc >> 8, cc & 0xFF] + safe_frame(rng, 2)), D)
    # 负载翻位
    fl = safe_frame(rng, 20)
    fl[7] ^= 0x10
    await run_case(bus, model, "负载翻一位", items_of(fl), D, {"good": 0, "bad": 1})
    # 7E 7E 03 ...：第二个 7E 是长度（>64）→ 坏，后面不再起帧
    fB = safe_frame(rng, 3)
    await run_case(bus, model, "7E 7E 03", items_of([0x7E] + fB), D, {"good": 0, "bad": 1})
    c = await bus.counters()
    m = model.counters()
    assert (c["good"], c["bad"]) == (m["good"], m["bad"]), f"FRAME 结束：硬件 good/bad {c}，模型 {m}"
    assert c["good"] >= 10 and c["bad"] >= 10


@cocotb.test()
async def test_ferr(dut):
    """FERR：停止位为 0 的字符计帧错、照样进缓冲；帧内出现时整帧作废（不计好坏），解析器回去找 0x7E。"""
    bus = await setup(dut)
    D = 16
    await config(bus, True, D)
    model = ref.RxModel()
    rng = random.Random(0xFE77)

    await run_case(bus, model, "HUNT 里的帧错字节", items_of([0x41], {0}), D, {"good": 0, "bad": 0, "ferr": 1})
    fA = safe_frame(rng, 3)
    await run_case(bus, model, "帧错的 0x7E 不当帧头", items_of(fA, {0}), D, {"good": 0, "bad": 0, "ferr": 1})
    await run_case(bus, model, "帧错的 0x7E 后紧跟好帧", items_of([0x7E] + safe_frame(rng, 4), {0}), D,
                   {"good": 1, "bad": 0, "ferr": 1})
    fL = safe_frame(rng, 3)
    await run_case(bus, model, "长度字节帧错", items_of(fL, {1}), D, {"good": 0, "bad": 0, "ferr": 1})
    fL0 = [0x7E, 0x00] + safe_frame(rng, 2)[2:]
    await run_case(bus, model, "长度 0 的字节帧错（作废，不计坏帧）", items_of(fL0, {1}), D, {"good": 0, "bad": 0, "ferr": 1})
    fP = safe_frame(rng, 12)
    await run_case(bus, model, "负载第 5 字节帧错", items_of(fP, {2 + 4}), D, {"good": 0, "bad": 0, "ferr": 1})
    fP1 = safe_frame(rng, 12)
    await run_case(bus, model, "负载首字节帧错", items_of(fP1, {2}), D, {"good": 0, "bad": 0, "ferr": 1})
    fH = safe_frame(rng, 6)
    await run_case(bus, model, "CRC 高字节帧错", items_of(fH, {len(fH) - 2}), D, {"good": 0, "bad": 0, "ferr": 1})
    fLo = safe_frame(rng, 6)
    await run_case(bus, model, "CRC 低字节帧错", items_of(fLo, {len(fLo) - 1}), D, {"good": 0, "bad": 0, "ferr": 1})
    fBad = safe_frame(rng, 6)
    fBad[-2] ^= 0xFF
    if 0x7E in fBad[1:]:
        fBad[-2] ^= 0x01
    await run_case(bus, model, "CRC 错的帧在低字节帧错（不计坏帧）", items_of(fBad, {len(fBad) - 1}), D,
                   {"good": 0, "bad": 0, "ferr": 1})
    await run_case(bus, model, "作废后好帧", items_of(safe_frame(rng, 9)), D, {"good": 1, "bad": 0, "ferr": 0})
    # 作废后剩下的负载里有一个完整好帧：解析器从下一个字节起在 HUNT 里找到它
    inner = ref.good_frame([0x10, 0x20])
    assert 0x7E not in inner[1:]
    pl = no7e(rng, 3) + inner + no7e(rng, 2)
    outer = ref.good_frame(pl)
    if 0x7E in outer[-2:]:
        outer[-2:] = [0x00, 0x00]
    await run_case(bus, model, "作废后剩余字节里起出内层帧", items_of(outer, {3}), D, {"good": 1, "bad": 0, "ferr": 1})
    # 帧内连续两个帧错：一次作废
    fT = safe_frame(rng, 10)
    await run_case(bus, model, "帧内连续两个帧错", items_of(fT, {4, 5}), D, {"good": 0, "bad": 0, "ferr": 2})
    # 负载里帧错的 0x7E：作废，且不当帧头
    fE = ref.good_frame(no7e(rng, 3) + [0x7E] + no7e(rng, 3))
    rest = fE[6:]
    assert 0x7E not in rest[1:] or True
    await run_case(bus, model, "负载里帧错的 0x7E", items_of(fE, {5}), D)
    c = await bus.counters()
    m = model.counters()
    assert (c["good"], c["bad"], c["ferr"]) == (m["good"], m["bad"], m["ferr"]), f"FERR 结束：硬件 {c}，模型 {m}"
    assert model.p.aborts >= 10, f"bench：帧内作废只有 {model.p.aborts} 次"


# ============================================================ LOOPBACK

@cocotb.test()
async def test_loopback(dut):
    """LOOPBACK：开时 txd 接到接收线；关时接收线恒为 1，收不到，发送照常。"""
    bus = await setup(dut)
    D = 16
    assert await bus.read(CTRL) == 0, "复位后 CTRL 应为 0（回环关）"
    txr = EdgeRec(dut.u_core.txd)
    rxr = EdgeRec(dut.u_core.rxd)
    await bus.write(DIV, D)
    fr = ref.good_frame([0x5A, 0xC3, 0x00, 0xFF])
    items = items_of(fr)

    async def off_case(what):
        txr.take()
        rxr.take()
        c0 = await bus.counters()
        await send(bus, items + [(0x66, 1)], D, what)
        tev, rev = txr.take(), rxr.take()
        dec = decode_line(tev, D)
        assert dec == [(b, 1) for b in fr] + [(0x66, 0)], f"[{what}] 回环关时发送端应照常发出 {len(fr) + 1} 个字符，txd 解码得 {dec}"
        assert rev == [], f"[{what}] 回环关时 u_core.rxd 应恒为 1，实际有 {len(rev)} 次跳变，第一个 {rev[:1]}"
        assert int(dut.u_core.rxd.value) == 1, f"[{what}] 回环关时 u_core.rxd = 0"
        lvl = await bus.read(RX_LEVEL)
        assert lvl == 0, f"[{what}] 回环关时 RX_LEVEL = {lvl}，期望 0"
        assert await bus.read(RX_DATA) == EMPTY, f"[{what}] 回环关时 RX_DATA 应为空"
        c1 = await bus.counters()
        assert c1 == c0, f"[{what}] 回环关时计数变了：{c0} → {c1}"
        assert await bus.read(TX_LEVEL) == 0, f"[{what}] 发完后 TX_LEVEL 应为 0"

    await off_case("复位后回环关")
    await bus.write(CTRL, 1)
    v = await bus.read(CTRL)
    assert v == 1, f"写 CTRL=1 后读出 {v:#x}，期望 1"
    st = await bus.read(STATUS)
    assert st == 0xED, f"回环开、全空闲时 STATUS = {st:#x}，期望 0xED（LOOPBACK bit7）"
    txr.take()
    rxr.take()
    c0 = await bus.counters()
    await send(bus, items + [(0x66, 1)], D, "回环开")
    tev, rev = txr.take(), rxr.take()
    assert rev == tev and len(tev) > 0, f"回环开时 u_core.rxd 的跳变应与 txd 相同：txd {len(tev)} 次，rxd {len(rev)} 次"
    got = await drain(bus)
    cmp_bytes("回环开", got, [b for b in fr] + [0x166])
    c1 = await bus.counters()
    assert (c1["good"] - c0["good"], c1["ferr"] - c0["ferr"]) == (1, 1), f"回环开时收一好帧一帧错：{c0} → {c1}"
    # 其他位写入无效：bit0=0 关回环
    await bus.write(CTRL, 0xFFFF_FFFF_FFFF_FFFE)
    v = await bus.read(CTRL)
    assert v == 0, f"写 CTRL=0x...FFFE 后读出 {v:#x}，期望 0"
    await off_case("回环再关")
    await bus.write(CTRL, 3)
    v = await bus.read(CTRL)
    assert v == 1, f"写 CTRL=3 后读出 {v:#x}，期望 1（只有 bit0）"
    await send(bus, [(0x12, 0)], D, "CTRL=3")
    got = await drain(bus)
    cmp_bytes("CTRL=3 回环开", got, [0x12])
    txr.task.cancel()
    rxr.task.cancel()


# ============================================================ REF

@cocotb.test()
async def test_ref(dut):
    """REF：经回环发随机帧（好帧和七种坏法、帧间杂字节，含溢出段），接收缓冲内容和四个计数与参考模型逐位相同。"""
    bus = await setup(dut)
    rng = random.Random(random.getrandbits(32))
    model = ref.RxModel()
    tally = {k: 0 for k in ("good",) + ref.KINDS}
    total_bytes = 0

    async def chunk(items, D, pop=True, what=""):
        nonlocal total_bytes
        await config(bus, True, D)
        model.receive_all(items)
        await send(bus, items, D, what)
        total_bytes += len(items)
        lvl = await bus.read(RX_LEVEL)
        assert lvl == len(model.buf), f"[{what}] RX_LEVEL = {lvl}，模型 {len(model.buf)}"
        if pop:
            got = await drain(bus)
            exp = [model.pop() for _ in range(len(model.buf))]
            cmp_bytes(what, got, exp)
        c = await bus.counters()
        m = model.counters()
        for k in ("good", "bad", "ferr", "ovf"):
            assert c[k] == m[k], f"[{what}] {k} 计数 = {c[k]}，模型 {m[k]}（硬件 {c}，模型 {m}）"
        assert c["txdrop"] == 0, f"[{what}] TXDROP_CNT = {c['txdrop']}，期望 0"

    def stream(n_frames, D):
        kinds = ref.plan_kinds(rng, n_frames)
        items_list = []
        for k in kinds:
            tally[k] += 1
            items_list.append(ref.make_item(rng, k))
        return items_list

    for D, n in ((16, 240), (100, 35)):
        frames = stream(n, D)
        buf = []
        ci = 0
        for it in frames:
            if len(buf) + len(it) > 1000:
                await chunk(buf, D, what=f"D={D} 段 {ci}")
                ci += 1
                buf = []
            buf += it
        buf += ref.flush_items(model.p.state)
        await chunk(buf, D, what=f"D={D} 段 {ci}")
    # 溢出段：1000 + 24（正好满）+ 其余（溢出），中间不读
    D = 16
    seq = []
    for it in stream(36, D):
        seq += it
    while len(seq) < 1100:
        seq += ref.make_item(rng, "good")
        tally["good"] += 1
    seq = seq[:1100]
    seq += ref.flush_items("LEN")      # 末尾一定加一个帧错字节，保证回到 HUNT
    await chunk(seq[:1000], D, pop=False, what="溢出段 A")
    await chunk(seq[1000:1024], D, pop=False, what="溢出段 B（正好满）")
    assert len(model.buf) == 1024 and model.ovf == 0
    await chunk(seq[1024:], D, pop=True, what="溢出段 C")
    assert model.ovf >= 70, f"bench：溢出段只溢出 {model.ovf} 个"
    m = model.counters()
    dut._log.info(f"REF：{total_bytes} 字节，帧项 {tally}，计数 {m}，帧内作废 {model.p.aborts}")
    for k in ref.KINDS:
        assert tally[k] >= 5, f"bench：坏法 {k} 只有 {tally[k]} 个"
    assert m["good"] > 100 and m["bad"] > 40 and m["ferr"] >= 10 and m["ovf"] >= 70 and model.p.aborts >= 8, (
        f"bench：REF 的覆盖不够：计数 {m}，帧内作废 {model.p.aborts}")
