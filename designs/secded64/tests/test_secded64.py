"""secded64（softreg shell）的 cocotb 测试：只经总线端口驱动（rst_n、reg_*），只读 reg_rdata、reg_rvalid。

总线驱动器（Bus）每个时钟周期在下降沿驱动输入，随后在 ReadOnly 采样输出（即下一个上升沿 shell 看到的值），并检查：
- 每次读恰好一个 reg_rvalid 脉冲，延迟（读被采样的沿之后第 L 拍）在 1..3 之间且固定不变（spec 第 6 节）；
- 没有读等待应答时 reg_rvalid 为 0（无多余脉冲），rst_n 为低期间 reg_rvalid 为 0；
- 写后至少隔 4 拍才发读（spec 第 5 节），读之间留 1 拍空闲（主机是串行的）。
每次读的期望值由寄存器级参考模型 secded_ref.RoleModel 给出（spec 第 4 节），64 位全字比较。
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

import secded_ref as ref

MASK64 = ref.MASK64
MAX_LAT = 3          # spec 第 6 节：固定 1..3 拍
WR_RD_GAP = 4        # spec 第 5 节：写在沿 t，读在沿 t+4 或更晚
NAMES = {0: "ID", 1: "WR_COUNT", 2: "SUMMARY", 4: "ENC_DATA", 5: "ENC_CHECK"}
for _k in range(3):
    NAMES[ref.a_dec_data(_k)] = f"DEC_DATA[{_k}]"
    NAMES[ref.a_dec_check(_k)] = f"DEC_CHECK[{_k}]"
    NAMES[ref.a_dec_out(_k)] = f"DEC_OUT[{_k}]"
    NAMES[ref.a_dec_info(_k)] = f"DEC_INFO[{_k}]"


def rname(a):
    return f"{NAMES.get(a, 'idx')}({a:#x})"


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.k = 0               # 已处理的下降沿个数；在第 k 个下降沿驱动的输入被其后的上升沿采样
        self.in_reset = True
        self.pending = None      # (采样序号, 地址)
        self.lat = None          # 观察到的读延迟（固定）
        self.got = None
        self.last_wr = -100
        self.model = ref.RoleModel()
        self.reads = 0
        self.writes = 0

    def _drive(self, rst_n=1, rd=0, wr=0, addr=0, wdata=0):
        d = self.dut
        d.rst_n.value = rst_n
        d.reg_read.value = rd
        d.reg_write.value = wr
        d.reg_addr.value = addr
        d.reg_wdata.value = wdata

    async def step(self, **kw):
        """等下一个下降沿：驱动这一拍的输入，再在 ReadOnly 采样并检查 rvalid/rdata。
        采到的就是随后的上升沿（shell 采样的沿）看到的输出，包括刚驱动的输入经组合逻辑造成的变化。"""
        await FallingEdge(self.dut.clk)
        self.k += 1
        self._drive(**kw)
        self.in_reset = kw.get("rst_n", 1) == 0
        if kw.get("rd") and not self.in_reset:
            self.pending = (self.k, kw.get("addr", 0))
            self.got = None
        await ReadOnly()
        rv = int(self.dut.reg_rvalid.value)
        if self.in_reset:
            assert rv == 0, f"周期 {self.k}: rst_n 为低期间 reg_rvalid=1（spec 第 1 节要求为 0）"
        elif self.pending is not None:
            t0, a = self.pending
            lat = self.k - t0
            if rv:
                if self.lat is None:
                    assert 1 <= lat <= MAX_LAT, f"周期 {self.k}: 读 {rname(a)} 的 rvalid 延迟 {lat} 拍，spec 要求 1..3"
                    self.lat = lat
                assert lat == self.lat, (
                    f"周期 {self.k}: 读 {rname(a)} 的 rvalid 延迟 {lat} 拍，此前的读是 {self.lat} 拍（spec：固定值）")
                self.got = int(self.dut.reg_rdata.value)
                self.pending = None
            else:
                assert lat < MAX_LAT, (
                    f"周期 {self.k}: 读 {rname(a)}（周期 {t0} 发出）{lat} 拍内没有 reg_rvalid（spec：1..3 拍内应答）")
        else:
            assert rv == 0, (f"周期 {self.k}: 没有未应答的读，reg_rvalid 却为 1（多余脉冲、持续超过一拍，"
                             f"或复位释放后的第一拍；输入 {kw}）")

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def reset(self, cycles=10, variant=0):
        """rst_n 低 cycles 拍；复位的最后几拍发写和读（spec 第 1 节：丢弃，不应答、不计数）。
        variant 0：倒数第 3 拍写 DEC_DATA[1]，倒数第 2 拍读 ID，最后一拍写 ENC_DATA；
        variant 1：倒数第 3 拍写 ENC_DATA，倒数第 2 拍写 DEC_CHECK[2]，最后一拍读 ID。"""
        self.in_reset = True
        self.pending = None
        junk = {
            0: {cycles - 3: dict(wr=1, addr=ref.a_dec_data(1), wdata=0x1234),
                cycles - 2: dict(rd=1, addr=ref.A_ID),
                cycles - 1: dict(wr=1, addr=ref.A_ENC_DATA, wdata=0xDEAD_BEEF_0BAD_F00D)},
            1: {cycles - 3: dict(wr=1, addr=ref.A_ENC_DATA, wdata=0x0123_4567_89AB_CDEF),
                cycles - 2: dict(wr=1, addr=ref.a_dec_check(2), wdata=0x5A),
                cycles - 1: dict(rd=1, addr=ref.a_dec_info(0))},
        }[variant]
        for i in range(cycles):
            await self.step(rst_n=0, **junk.get(i, {}))
        await self.step()   # 驱动 rst_n=1：复位释放后的第一个沿，没有未应答的读，rvalid 须为 0
        self.model.reset()
        self.last_wr = -100
        await self.idle(2)

    async def write(self, addr, val):
        await self.step(wr=1, addr=addr, wdata=val & MASK64)
        self.last_wr = self.k
        self.model.write(addr, val)
        self.writes += 1
        await self.step()   # 1 拍空闲

    async def read_raw(self, addr):
        while self.k + 1 - self.last_wr < WR_RD_GAP:
            await self.step()
        await self.step(rd=1, addr=addr)   # 在 step 内登记为未应答的读
        for _ in range(MAX_LAT + 1):
            if self.pending is None:
                break
            await self.step()
        assert self.got is not None, f"周期 {self.k}: 读 {rname(addr)} 未得到应答"
        self.reads += 1
        await self.step()   # 应答后 1 拍空闲，便于检查 rvalid 只高一拍
        return self.got

    async def read(self, addr, ctx=""):
        got = await self.read_raw(addr)
        want = self.model.read(addr)
        assert got == want, f"周期 {self.k}: 读 {rname(addr)} = {got:#018x}，应为 {want:#018x} {ctx}"
        return got


async def start(dut, variant):
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    Clock(dut.clk, 10, unit="ns").start()
    bus = Bus(dut)
    await bus.reset(variant=variant)
    return bus


UNMAPPED = [3, 6, 7, 20, 21, 23, 24, 31, 32, 0x100, 0x104, 0x1000, 0x10004, 0x20005, 0x2000B, 0x3FFFF, 0x3FFFC]


async def check_reset_values(bus, tag):
    """复位后（复位期间曾写 ENC_DATA、DEC_DATA[1]，应被丢弃）各寄存器的复位值，WR_COUNT 为 0。"""
    for a in list(range(24)) + UNMAPPED:
        got = await bus.read_raw(a)
        want = ref.RESET_VALUES.get(a, 0) if a < 24 else 0
        if a == ref.A_WR_COUNT:
            want = 0  # 本函数只读不写；复位期间的写不计数
        assert got == want, f"{tag} 复位后读 {rname(a)} = {got:#018x}，复位值应为 {want:#018x}"
    assert bus.model.wr_count == 0


def enc_ctx(d):
    return f"(ENC_DATA={d:#018x}，期望校验 {ref.check(d):#04x})"


@cocotb.test()
async def test_enc(dut):
    """ENC：编码槽。复位值、已知答案、全 0/全 1、64 个单热与单冷、稀疏/稠密/随机数据若干千；ENC_CHECK [63:8] 为 0。"""
    bus = await start(dut, 0)
    await check_reset_values(bus, "test_enc")
    assert (await bus.read(ref.A_ID)) == 0x5345434445443634, "ID 应为 0x5345434445443634"

    # 已知答案（与模型无关的常数）
    for d, c in [(0x1, 0x83), (0x0, 0x00), (MASK64, 0xFF), (0x8000000000000000, 0xC7), (0x2, 0x85), (0x8, 0x07)]:
        await bus.write(ref.A_ENC_DATA, d)
        got = await bus.read_raw(ref.A_ENC_CHECK)
        assert got == c, f"已知答案：ENC_DATA={d:#018x} 时 ENC_CHECK 读 {got:#018x}，应为 {c:#018x}"
        assert ref.check(d) == c
        await bus.read(ref.A_ENC_DATA, "（ENC_DATA 读回）")

    rng = random.Random(0x5EC_DED_E1C)
    data = []
    data += [1 << i for i in range(64)]
    data += [MASK64 ^ (1 << i) for i in range(64)]
    data += [0xAAAAAAAAAAAAAAAA, 0x5555555555555555, 0x00000000FFFFFFFF, 0xFFFFFFFF00000000,
             0x0123456789ABCDEF, 0xFEDCBA9876543210]
    for _ in range(500):   # 稀疏
        v = 0
        for b in rng.sample(range(64), rng.randint(2, 4)):
            v |= 1 << b
        data.append(v)
        data.append(MASK64 ^ v)  # 稠密
    data += [rng.getrandbits(64) for _ in range(3000)]

    seen_bits = [set() for _ in range(8)]
    for n, d in enumerate(data):
        await bus.write(ref.A_ENC_DATA, d)
        got = await bus.read_raw(ref.A_ENC_CHECK)
        want = ref.check(d)
        assert got >> 8 == 0, f"第 {n} 个数据：ENC_CHECK [63:8] 应为 0，读到 {got:#018x} {enc_ctx(d)}"
        assert got == want, f"第 {n} 个数据：ENC_CHECK 读 {got:#04x}，应为 {want:#04x} {enc_ctx(d)}"
        for j in range(8):
            seen_bits[j].add((want >> j) & 1)
        if n % 16 == 0:
            await bus.read(ref.A_ENC_DATA, "（ENC_DATA 读回）")

    # ENC_CHECK、ID 为只读：写入被忽略但计数；18 位地址全译码，ENC_DATA 的别名地址不影响 ENC_DATA
    await bus.write(ref.A_ENC_DATA, 0x1)
    await bus.write(ref.A_ENC_CHECK, 0xFF)
    await bus.write(ref.A_ID, 0)
    for b in range(5, 18):
        await bus.write(ref.A_ENC_DATA | (1 << b), MASK64)
    await bus.read(ref.A_ENC_DATA, "（写只读/别名地址之后）")
    got = await bus.read_raw(ref.A_ENC_CHECK)
    assert got == 0x83, f"写只读的 ENC_CHECK 与别名地址后 ENC_CHECK 读 {got:#x}，应为 0x83"
    await bus.read(ref.A_ID, "（写 ID 后）")
    for a in UNMAPPED:
        await bus.read(a, "（未映射索引读 0）")
    await bus.read(ref.A_WR_COUNT, f"（共 {bus.writes} 次写）")
    assert all(s == {0, 1} for s in seen_bits), "激励自检：每个校验位都应出现 0 和 1"
    dut._log.info(f"test_enc: {len(data)} 个数据字，{bus.writes} 次写，{bus.reads} 次读，读延迟 {bus.lat} 拍，{bus.k} 拍")


def dec_ctx(k, cw, flips):
    o, p, s = ref.decode(cw)
    return (f"(槽 {k}，码字 {cw:#020x}，翻转位 {list(flips)}，期望 out={o:#018x} pos={p} status={s})")


async def dec_batch(bus, items, rng, extra=False):
    """items[k] = (码字, 翻转位) 写入槽 k（写序随机，DEC_CHECK 高位有时带随机垃圾），然后读各槽结果与 SUMMARY。"""
    for k, (cw, flips) in enumerate(items):
        d, c = cw & MASK64, cw >> 64
        ops = []
        if not (d == bus.model.dd[k] and rng.random() < 0.3):
            ops.append((ref.a_dec_data(k), d))
        cw_val = c | (rng.getrandbits(56) << 8 if rng.random() < 0.25 else 0)
        if not (c == bus.model.dc[k] and rng.random() < 0.3):
            ops.append((ref.a_dec_check(k), cw_val))
        if rng.random() < 0.5:
            ops.reverse()
        for a, v in ops:
            await bus.write(a, v)
        assert bus.model.cw(k) == cw
    for k, (cw, flips) in enumerate(items):
        o, p, s = ref.decode(cw)
        assert s == len(flips), f"模型自检：{len(flips)} 位翻转得到 status {s}"
        got = await bus.read_raw(ref.a_dec_out(k))
        assert got == o, f"周期 {bus.k}: DEC_OUT[{k}] 读 {got:#018x}，应为 {o:#018x} {dec_ctx(k, cw, flips)}"
        got = await bus.read_raw(ref.a_dec_info(k))
        gp, gs, gr = got & 0x7F, (got >> 8) & 3, got & ~0x37F
        assert got == (p | (s << 8)), (
            f"周期 {bus.k}: DEC_INFO[{k}] 读 {got:#06x}（pos={gp} status={gs} 保留位={gr:#x}），"
            f"应为 {p | (s << 8):#06x} {dec_ctx(k, cw, flips)}")
    got = await bus.read_raw(ref.A_SUMMARY)
    want = bus.model.read(ref.A_SUMMARY)
    assert got == want, (f"周期 {bus.k}: SUMMARY 读 {got:#x}，应为 {want:#x}（各槽 status "
                         f"{[ref.decode(c)[2] for c, _ in items]}）")
    if extra:
        for k in range(3):
            await bus.read(ref.a_dec_data(k), "（DEC_DATA 读回）")
            await bus.read(ref.a_dec_check(k), "（DEC_CHECK 读回，[63:8] 为 0）")
        await bus.read(ref.A_WR_COUNT, f"（共 {bus.writes} 次写）")


@cocotb.test()
async def test_dec(dut):
    """DEC：8 个数据字上每个槽都穷举 72 个单比特位置、合起来穷举 2,556 个双比特组合（轮换分配到三个槽），
    再加 3000 批随机数据（每槽独立的数据和 0/1/2 位翻转）。检查 DEC_OUT、DEC_INFO（pos、status、保留位 0）、SUMMARY，
    写序（先 CHECK 后 DATA 与反序）、DEC_CHECK [63:8] 丢弃、读回、只读寄存器忽略写、WR_COUNT。"""
    bus = await start(dut, 1)
    await check_reset_values(bus, "test_dec")
    rng = random.Random(0xDEC_0DE)

    words = [0, MASK64, 0x1, 0x8000000000000000, 0xAAAAAAAAAAAAAAAA, 0x5555555555555555,
             rng.getrandbits(64), rng.getrandbits(64)]
    pairs = [(a, b) for a in range(72) for b in range(a + 1, 72)]
    assert len(pairs) == 2556
    single_cov = [set() for _ in range(3)]
    pair_cov = set()
    batches = 0
    for w, d in enumerate(words):
        cw0 = ref.codeword(d)
        queues = [[] for _ in range(3)]
        for k in range(3):
            queues[k].append((cw0, ()))
            order = list(range(72))
            rng.shuffle(order)
            queues[k] += [(cw0 ^ (1 << b), (b,)) for b in order]
        for n, (a, b) in enumerate(pairs):
            queues[(n + w) % 3].append((cw0 ^ (1 << a) ^ (1 << b), (a, b)))
        for k in range(3):
            q0 = queues[k][73:]
            rng.shuffle(q0)
            queues[k] = queues[k][:73] + q0
        nb = max(len(q) for q in queues)
        for i in range(nb):
            items = [q[i] if i < len(q) else (cw0, ()) for q in queues]
            await dec_batch(bus, items, rng, extra=(i % 200 == 0))
            batches += 1
            for k, (_, f) in enumerate(items):
                if len(f) == 1:
                    single_cov[k].add(f[0])
                elif len(f) == 2:
                    pair_cov.add(f)
        dut._log.info(f"test_dec: 数据字 {w} ({d:#018x}) 完成，周期 {bus.k}")

    assert all(len(s) == 72 for s in single_cov), "激励自检：每个槽都应覆盖 72 个单比特位置"
    assert len(pair_cov) == 2556, "激励自检：应覆盖 2,556 个双比特组合"

    # 只读寄存器的写被忽略（计数）
    for a in [ref.a_dec_out(k) for k in range(3)] + [ref.a_dec_info(k) for k in range(3)] + [ref.A_SUMMARY, ref.A_WR_COUNT]:
        await bus.write(a, rng.getrandbits(64))
    await dec_batch(bus, [(ref.codeword(1) ^ 1, (0,)), (ref.codeword(2) ^ (1 << 71), (71,)),
                     (ref.codeword(3) ^ (1 << 64) ^ (1 << 70), (64, 70))], rng, extra=True)

    # 随机
    for i in range(3000):
        items = []
        for k in range(3):
            d = rng.getrandbits(64) if rng.random() < 0.8 else rng.choice([0, MASK64, 1 << rng.randrange(64)])
            nf = rng.randrange(3)
            f = tuple(sorted(rng.sample(range(72), nf)))
            cw = ref.codeword(d)
            for b in f:
                cw ^= 1 << b
            items.append((cw, f))
        await dec_batch(bus, items, rng, extra=(i % 100 == 0))
        batches += 1
    await bus.read(ref.A_WR_COUNT, f"（共 {bus.writes} 次写）")
    dut._log.info(f"test_dec: {batches} 批，{bus.writes} 次写，{bus.reads} 次读，读延迟 {bus.lat} 拍，{bus.k} 拍")
