"""murmur3 的寄存器总线驱动（cocotb），按 spec/architecture.md 第 2、3、4.4 节写。

只驱动顶层输入：clk 由 Clock 驱动，rst_n、reg_read、reg_write、reg_addr、reg_wdata 由这里驱动。
所有等待都有自己的上限：读 1023 拍内必须应答（板的超时），完成位在 LEN+64 拍内必须出现（spec 4.2）。
"""

from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge

from mmh3_ref import murmur3_x86_32, pack_words

M64 = (1 << 64) - 1

# 寄存器索引（spec 第 3 节）
ID, CONTROL, STATUS, SEED, LEN, HASH, COUNT, REJ_COUNT, IGN_COUNT, CYCLES = range(10)
DATA0 = 0x200
ID_VALUE = 0x4D4D4833

# 位
START, CLR_ERR = 0x1, 0x2
BUSY, DONE, ERR = 0x1, 0x2, 0x4

READ_TIMEOUT = 1023      # 板：1023 拍内不应答的读读成 0xBBBB...
MAX_LEN = 4096

NAMES = {ID: "ID", CONTROL: "CONTROL", STATUS: "STATUS", SEED: "SEED", LEN: "LEN", HASH: "HASH",
         COUNT: "COUNT", REJ_COUNT: "REJ_COUNT", IGN_COUNT: "IGN_COUNT", CYCLES: "CYCLES"}


def rname(addr):
    if addr in NAMES:
        return NAMES[addr]
    if DATA0 <= addr < DATA0 + 512:
        return f"DATA[{addr - DATA0}]"
    return f"reg {addr:#x}"


class Bus:
    """一个主机：每次访问一拍。self.cycle 是已过的 clk 上升沿数（从 start() 起）。"""

    def __init__(self, dut):
        self.dut = dut
        self.cycle = 0
        self.clock = None
        self.max_read_latency = 0

    def start_clock(self):
        self.clock = Clock(self.dut.clk, 10, unit="ns")
        self.clock.start()

    def stop_clock(self):
        try:
            if self.clock is not None:
                self.clock.stop()
        except Exception:
            pass

    async def edge(self):
        await RisingEdge(self.dut.clk)
        self.cycle += 1

    async def idle(self, n):
        if n > 0:
            await ClockCycles(self.dut.clk, n)
            self.cycle += n

    async def reset(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        d.rst_n.value = 1
        await self.edge()
        await self.edge()
        d.rst_n.value = 0
        for _ in range(5):
            await self.edge()
        d.rst_n.value = 1
        await self.edge()
        await self.edge()

    async def write(self, addr, data):
        """reg_write 高一拍；返回时写已在这一拍结束的上升沿被采样，可以立刻发下一个访问。"""
        d = self.dut
        d.reg_addr.value = addr
        d.reg_wdata.value = data & M64
        d.reg_write.value = 1
        await self.edge()
        d.reg_write.value = 0

    async def read(self, addr):
        """reg_read 高一拍，等 reg_rvalid（≤1023 拍）；返回 (值, 读被采样的那个上升沿的序号)。"""
        d = self.dut
        d.reg_addr.value = addr
        d.reg_read.value = 1
        await self.edge()
        d.reg_read.value = 0
        sampled = self.cycle
        for lat in range(1, READ_TIMEOUT + 1):
            await ReadOnly()
            v = d.reg_rvalid.value
            if v.is_resolvable and int(v) == 1:
                r = d.reg_rdata.value
                assert r.is_resolvable, (
                    f"cycle {self.cycle}: 读 {rname(addr)} 时 reg_rdata 不是确定值（{r}）")
                val = int(r)
                self.max_read_latency = max(self.max_read_latency, lat)
                await self.edge()
                return val, sampled
            await self.edge()
        raise AssertionError(
            f"cycle {self.cycle}: 读 {rname(addr)}（索引 {addr:#x}）在 {READ_TIMEOUT} 拍内没有 reg_rvalid 应答")

    async def rd(self, addr):
        v, _ = await self.read(addr)
        return v

    async def expect(self, addr, want, ctx=""):
        got, at = await self.read(addr)
        assert got == want, (
            f"cycle {at}: {ctx}读 {rname(addr)} 得 {got:#018x}，应为 {want:#018x}")
        return got

    async def load(self, data, seed, pad=None, nwords=None, seed_hi=0):
        """写 SEED、LEN、DATA[0..]（spec 4.4 的顺序，背靠背每拍一个写）。"""
        await self.write(SEED, ((seed_hi & 0xFFFFFFFF) << 32) | (seed & 0xFFFFFFFF))
        await self.write(LEN, len(data))
        for k, w in enumerate(pack_words(data, nwords=nwords, pad=pad)):
            await self.write(DATA0 + k, w)

    async def wait_done(self, start_cycle, length, ctx="", gap=None):
        """轮询 STATUS 直到 DONE=1、BUSY=0。超过 spec 的 LEN+64 拍（LEN=0 时 64 拍）还没完成就失败。"""
        limit = length + 64
        if gap is None:
            gap = 2 if length <= 64 else 16
        while True:
            st, at = await self.read(STATUS)
            if (st & (BUSY | DONE)) == DONE:
                return st, at
            # 读在上升沿 at 采样，看到的是 at-1 及以前各沿的结果
            assert (at - 1 - start_cycle) < limit + 2, (
                f"cycle {at}: {ctx}启动（cycle {start_cycle}）后 {at - 1 - start_cycle} 拍，"
                f"STATUS = {st:#x}，仍未见 DONE=1/BUSY=0（spec：至多 LEN+64 = {limit} 拍完成）")
            assert (st & BUSY) == BUSY, (
                f"cycle {at}: {ctx}启动后等待完成时 STATUS = {st:#x}：既不忙也没完成")
            await self.idle(gap)

    async def segment(self, data, seed, pad=None, ctx="", count_before=None, err=0,
                      seed_hi=0, nwords=None, check_cycles=True):
        """一整段：装载、START、紧跟一读看 BUSY=1/DONE=0、轮询完成、读 HASH（整个 64 位）。
        返回 (hash, cycles)。count_before 给了就检查 COUNT 恰好加 1。err：期望的 ERR 位。"""
        want = murmur3_x86_32(data, seed)
        L = len(data)
        ctx = f"{ctx}段 LEN={L} seed={seed:#010x}："
        await self.load(data, seed, pad=pad, nwords=nwords, seed_hi=seed_hi)
        await self.write(CONTROL, START)
        s = self.cycle
        st, at = await self.read(STATUS)
        assert st == (BUSY | err), (
            f"cycle {at}: {ctx}START 之后紧跟的读 STATUS = {st:#x}，应为 {BUSY | err:#x}"
            f"（BUSY=1、DONE=0，spec 第 2 节推论）")
        st, at = await self.wait_done(s, L, ctx)
        assert st == (DONE | err), f"cycle {at}: {ctx}完成后 STATUS = {st:#x}，应为 {DONE | err:#x}"
        got, at = await self.read(HASH)
        assert got == want, (
            f"cycle {at}: {ctx}HASH 读得 {got:#018x}，参考模型为 {want:#018x}"
            f"（[63:32] 应为 0；数据前 16 字节 {bytes(data[:16]).hex()}）")
        cyc, at = await self.read(CYCLES)
        if check_cycles:
            assert 1 <= cyc <= L + 64, (
                f"cycle {at}: {ctx}CYCLES = {cyc}，应在 1 到 LEN+64 = {L + 64} 之间")
        if count_before is not None:
            c, at = await self.read(COUNT)
            assert c == (count_before + 1) & M64, (
                f"cycle {at}: {ctx}COUNT = {c}，应为 {count_before + 1}（每完成一段加 1）")
        return got, cyc

    async def restart(self, length, want, ctx="", err=0):
        """不重写任何寄存器，只写 CONTROL=START，再等完成、读 HASH，应为 want。"""
        await self.write(CONTROL, START)
        s = self.cycle
        st, at = await self.read(STATUS)
        assert st == (BUSY | err), (
            f"cycle {at}: {ctx}再次 START 之后紧跟的读 STATUS = {st:#x}，应为 {BUSY | err:#x}")
        st, at = await self.wait_done(s, length, ctx)
        assert st == (DONE | err), f"cycle {at}: {ctx}完成后 STATUS = {st:#x}，应为 {DONE | err:#x}"
        got, at = await self.read(HASH)
        assert got == want, f"cycle {at}: {ctx}HASH 读得 {got:#018x}，应为 {want:#018x}"
        return got
