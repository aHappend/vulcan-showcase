"""manchester 测试共用的平台：时钟、复位、沿编号、softreg 总线驱动（含 rvalid 监视）、顶层帧收发。

沿编号：tb.edge() 在某个上升沿的时刻（RisingEdge 回调或其 ReadOnly）返回该沿的序号 e；
ReadOnly 里读到的寄存器输出是“沿 e 之后的值”（spec 的记法）。
在 RisingEdge 回调里驱动的输入在下一个沿（e+1）被采到。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

import mc_model as m

R = m.REG


def now_ps():
    return int(round(get_sim_time(unit="ps")))


class Tb:
    def __init__(self, dut):
        self.dut = dut
        self.t0 = None

    async def start(self):
        Clock(self.dut.clk, 10, unit="ns").start()
        await RisingEdge(self.dut.clk)
        self.t0 = now_ps()

    def edge(self):
        return (now_ps() - self.t0) // 10000

    async def skip(self, cycles):
        """在某个上升沿的时刻调用：前进恰好 cycles 个沿，返回时在 RisingEdge 回调里（可以驱动）。"""
        cycles = int(cycles)
        if cycles <= 0:
            return
        if cycles >= 3:
            await Timer(cycles * 10 - 5, unit="ns")
            await RisingEdge(self.dut.clk)
        else:
            for _ in range(cycles):
                await RisingEdge(self.dut.clk)

    async def reset(self, cycles=5, inputs=None):
        dut = self.dut
        for name, v in (inputs or {}).items():
            getattr(dut, name).value = v
        dut.rst_n.value = 0
        for _ in range(cycles):
            await RisingEdge(dut.clk)
        dut.rst_n.value = 1
        await RisingEdge(dut.clk)


class Bus:
    """softreg 主机：读不重叠，写可以紧跟。记录每个读的发出沿和 rvalid 的所有高电平拍，check() 逐读核对恰好一个。"""

    def __init__(self, tb):
        self.tb = tb
        self.dut = tb.dut
        self.issues = []   # 读被采到的沿 r
        self.highs = []    # rvalid 为 1 的拍（沿 e 之后的值）
        self.lats = []
        self.nwrites = 0

    def init_inputs(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0

    def start_monitor(self):
        cocotb.start_soon(self._mon())

    async def _mon(self):
        d = self.dut
        await ReadOnly()
        while True:
            if d.reg_rvalid.value.is_resolvable and int(d.reg_rvalid.value) == 1:
                self.highs.append(self.tb.edge())
                await RisingEdge(d.clk)
                await ReadOnly()
            else:
                await RisingEdge(d.reg_rvalid)
                await ReadOnly()

    async def write(self, addr, val):
        d = self.dut
        d.reg_addr.value = addr
        d.reg_wdata.value = val & m.MASK64
        d.reg_write.value = 1
        await RisingEdge(d.clk)
        d.reg_write.value = 0
        self.nwrites += 1

    async def read(self, addr):
        d = self.dut
        d.reg_addr.value = addr
        d.reg_read.value = 1
        await RisingEdge(d.clk)
        r = self.tb.edge()
        self.issues.append(r)
        d.reg_read.value = 0
        k = 1
        while True:
            await ReadOnly()
            if d.reg_rvalid.value.is_resolvable and int(d.reg_rvalid.value) == 1:
                val = int(d.reg_rdata.value)
                break
            if k >= 1100:
                raise AssertionError(
                    f"读寄存器 0x{addr:05x}（{m.REG_NAME.get(addr, '未列')}）在沿 {r} 发出，1100 拍内没有 reg_rvalid（要求 ≤1023 拍）")
            await RisingEdge(d.clk)
            k += 1
        assert k <= 1023, f"读 0x{addr:05x} 在沿 {r} 发出，第 {k} 拍才有 reg_rvalid（要求 ≤1023 拍）"
        self.lats.append(k)
        await RisingEdge(d.clk)
        return val

    def check(self, where=""):
        """每个读恰好一个 rvalid 高拍，第一个读之前没有、两读之间没有多余的。"""
        hi = sorted(self.highs)
        iss = self.issues
        bounds = iss + [1 << 60]
        before = [h for h in hi if h < (iss[0] if iss else 1 << 60)]
        assert not before, f"{where}没有读时出现了 reg_rvalid（沿 {before[:5]}）"
        j = 0
        for i, r in enumerate(iss):
            nxt = bounds[i + 1]
            cnt = []
            while j < len(hi) and hi[j] < nxt:
                if hi[j] >= r:
                    cnt.append(hi[j])
                j += 1
            assert len(cnt) == 1, (f"{where}第 {i} 个读（沿 {r} 采到）对应 {len(cnt)} 个 reg_rvalid 高拍 {cnt[:5]}，"
                                   f"要求恰好 1 个")

    async def read_expect(self, addr, want, mask=m.MASK64, what=""):
        got = await self.read(addr)
        assert (got & mask) == (want & mask), (
            f"{what}读 {m.REG_NAME.get(addr, hex(addr))}(0x{addr:x}) 得 0x{got:x}，期望 0x{want:x}"
            f"（比较位 0x{mask:x}），沿 {self.tb.edge()}")
        return got


# ------------------------------------------------------------ 顶层：一帧的收发与核对
async def top_setup(dut):
    tb = Tb(dut)
    bus = Bus(tb)
    bus.init_inputs()
    dut.rst_n.value = 1
    await tb.start()
    bus.start_monitor()
    await tb.reset(5)
    return tb, bus


async def check_counters(bus, model, what=""):
    for c in m.COUNTERS:
        await bus.read_expect(R[c], model.cnt[c], what=f"{what}计数器 ")


async def wait_idle(tb, bus, D, N, what=""):
    """TX_START 被接受之后：先确认 TX_BUSY 立即可见，跳过帧时间，再 poll STATUS.IDLE。"""
    st = await bus.read(R["STATUS"])
    assert st & m.ST_TX_BUSY and not st & m.ST_IDLE, (
        f"{what}写 TX_START 后紧跟读 STATUS = 0x{st:x}，期望 TX_BUSY=1、IDLE=0（spec §7.4）")
    total = (8 * N + 4) * D
    await tb.skip(max(0, total - 40))
    for i in range(4000):
        st = await bus.read(R["STATUS"])
        if st & m.ST_IDLE:
            return i
    raise AssertionError(f"{what}D={D} N={N} 的帧开始后 {total} 拍又 poll 4000 次，STATUS 仍不是 IDLE（0x{st:x}）")


async def send_frame(tb, bus, model, D, data, flips=None, write_cfg=True, push=True, what=""):
    """写一帧（CLEAR=1、CTRL=1、DIV、FLIP0..7、数据、TX_START），等 IDLE，模型同步算完。返回模型的帧信息。"""
    flips = flips or [(0, 0)] * 8
    if write_cfg:
        for a, v in [(R["CLEAR"], 1), (R["CTRL"], 1), (R["DIV"], D)] + [
                (R[f"FLIP{k}"], (p & 0xFFFF) | (e << 16)) for k, (p, e) in enumerate(flips)]:
            await bus.write(a, v)
            model.write(a, v)
    if push:
        for b in data:
            await bus.write(R["TX_DATA"], b)
            model.write(R["TX_DATA"], b)
    N = len(data)
    await bus.write(R["TX_START"], N)
    rej = model.write(R["TX_START"], N)
    assert not rej, f"测试内部错误：模型拒绝了 D={D} N={N}（{rej}）"
    await wait_idle(tb, bus, D, N, what)
    return model.run_frame()


async def drain_rx(bus, model, what=""):
    """按模型的记录逐帧读 RX_LEN 和 RX_DATA 并与模型逐位比较；返回 [(r, n, bytes)]。"""
    out = []
    while model.rxl:
        r, n = model.rxl[0]
        want_len = model.read(R["RX_LEN"])
        got = await bus.read(R["RX_LEN"])
        assert got == want_len, (f"{what}RX_LEN 读得 0x{got:x}（有效 {got >> 16 & 1}，r={got >> 12 & 7}，n={got & 0x7FF}），"
                                 f"期望 0x{want_len:x}（r={r}，n={n}）")
        bs = []
        for j in range(n):
            want = model.read(R["RX_DATA"])
            g = await bus.read(R["RX_DATA"])
            assert g == want, f"{what}帧（n={n}）第 {j} 字节 RX_DATA 读得 0x{g:x}，期望 0x{want:x}"
            bs.append(g & 0xFF)
        out.append((r, n, bs))
    return out


def rand_data(rng, n):
    kind = rng.random()
    if kind < 0.08:
        return [0x00] * n
    if kind < 0.16:
        return [0xFF] * n
    if kind < 0.22:
        return [rng.choice([0x55, 0xAA, 0x0F, 0xF0, 0x01, 0x80]) for _ in range(n)]
    return [rng.randrange(256) for _ in range(n)]


def new_rng():
    """cocotb 在每个测试开始时按 RANDOM_SEED 和测试名播种 random，这里由它派生，可复现。"""
    return random.Random(random.getrandbits(64))
