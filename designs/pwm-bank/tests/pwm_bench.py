"""pwm_bank 的 cocotb 台架：softreg 寄存器总线驱动 + 与参考模型逐沿同步的检查。

时序约定（spec §2–§3）：台架停在“上升沿 e 之后 2 ns”这个位置驱动输入，这些输入在沿 e+1 被采样；
沿 e+1 之后 2 ns 采样输出，即 S(e+1)。每次读的期望值是模型在采样沿之前的状态 S(t-1)（R2/R8），
与读延迟无关；读延迟只要求 ≤ 1023 拍（L=1 由 test_func_regs 单独断言）。
长时间空闲用一个 Timer 跳过，模型用闭式推进。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

from pwm_model import PwmModel, reg_name, M32, NCH, RUN, BUSY, CLEAR, ENABLE, ch_reg, \
    OFF_PERIOD, OFF_DUTY, OFF_COUNT, OFF_HIGH, OFF_WRAPS

READ_TIMEOUT = 1023
M64 = (1 << 64) - 1


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = PwmModel()
        self.e = 0               # 最近一个上升沿的编号；台架在它之后 2 ns
        self.pending = []        # 已采样、未应答的读：(采样沿, idx, 期望值, 上下文)
        self.rst_low = True
        self.ctx = ""
        self.reads_done = 0
        self.latencies = []      # 每次读的应答延迟（应答所在 S(t') 的 t' − 采样沿 t；L=1 即 0）
        self.expect_no_reply = []  # 复位中采样的读（R1：不应答）

    # ---------------------------------------------------------------- 基本拍
    async def start(self):
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        Clock(d.clk, 10, unit="ns").start()
        await RisingEdge(d.clk)
        await Timer(2, unit="ns")
        self.e = 0
        self.m.now = 0

    def _sample_int(self, sig, what):
        v = sig.value
        if not v.is_resolvable:
            raise AssertionError(f"edge {self.e}: {what} is not 0/1 ({v}) [{self.ctx}]")
        return int(v)

    async def tick(self, read=None, write=None):
        """一拍：read=idx 或 None，write=(idx, data) 或 None，在沿 e+1 被采样。"""
        d = self.dut
        t = self.e + 1
        if read is not None:
            d.reg_read.value = 1
            d.reg_addr.value = read
        if write is not None:
            d.reg_write.value = 1
            d.reg_addr.value = write[0]
            d.reg_wdata.value = write[1] & M64
        # 模型：沿 t
        self.m.at(t - 1)
        if self.rst_low:
            if read is not None:
                self.expect_no_reply.append(t)
            self.m.reset_edge()
        else:
            if read is not None:
                self.pending.append((t, read, self.m.read(read), self.ctx))
            if write is not None:
                self.m.write(write[0], write[1])
            else:
                self.m.run_edges(1)
        await RisingEdge(d.clk)
        await Timer(2, unit="ns")
        self.e = t
        d.reg_read.value = 0
        d.reg_write.value = 0
        self._check_outputs()

    def _check_outputs(self):
        d = self.dut
        rv = self._sample_int(d.reg_rvalid, "reg_rvalid")
        if rv:
            if not self.pending:
                raise AssertionError(
                    f"edge {self.e}: reg_rvalid=1 with no read waiting for an answer "
                    f"(a read is answered by exactly one pulse; rst_n={'0' if self.rst_low else '1'}) [{self.ctx}]")
            ts, idx, want, ctx = self.pending.pop(0)
            got = self._sample_int(d.reg_rdata, "reg_rdata (with reg_rvalid=1)")
            self.reads_done += 1
            self.latencies.append(self.e - ts)
            assert got == want, (
                f"read {reg_name(idx)} (index {idx:#x}) sampled at edge {ts} (answered at edge {self.e}): "
                f"got {got:#x}, want {want:#x} (the value before that edge, spec R2/R8) [{ctx}]")
        if self.pending:
            ts = self.pending[0][0]
            if self.e - ts >= READ_TIMEOUT:
                raise AssertionError(
                    f"read {reg_name(self.pending[0][1])} sampled at edge {ts}: no reg_rvalid within "
                    f"{READ_TIMEOUT} cycles [{self.pending[0][3]}]")

    # ---------------------------------------------------------------- 操作
    async def reset(self, cycles=4):
        assert not self.pending
        self.rst_low = True
        self.dut.rst_n.value = 0
        for _ in range(cycles):
            await self.tick()
        self.rst_low = False
        self.dut.rst_n.value = 1

    async def write(self, idx, data):
        await self.tick(write=(idx, data))

    async def drain(self):
        while self.pending:
            await self.tick()

    async def read(self, idx):
        """读一次并等应答；期望值由模型给出（不符即失败）。返回读到的值；
        self.last_sample 是这次读的采样沿。"""
        await self.drain()
        n0 = self.reads_done
        await self.tick(read=idx)
        self.last_sample = self.e
        while self.reads_done == n0:
            await self.tick()
        return int(self.dut.reg_rdata.value)

    async def reads(self, idxs):
        """背靠背的读：相邻拍都 reg_read=1（R2：各得一个脉冲）。返回读到的值的列表。"""
        await self.drain()
        n0 = self.reads_done
        got = []
        for idx in idxs:
            await self.tick(read=idx)
            if self.reads_done > n0 + len(got):
                got.append(int(self.dut.reg_rdata.value))
        while self.reads_done < n0 + len(idxs):
            await self.tick()
            if self.reads_done > n0 + len(got):
                got.append(int(self.dut.reg_rdata.value))
        return got

    async def idle(self, k):
        """k 个空闲拍。k 大时用一个 Timer 跳过，期间计 reg_rvalid 的多余脉冲。"""
        if k <= 0:
            return
        if k <= 40 or self.pending:
            for _ in range(k):
                await self.tick()
            return
        await self.tick()
        k -= 1
        stray = []

        async def watch():
            while True:
                await RisingEdge(self.dut.reg_rvalid)
                stray.append(1)

        w = cocotb.start_soon(watch())
        self.m.at(self.e)
        self.m.run_edges(k)
        await Timer(10 * k, unit="ns")
        self.e += k
        w.cancel()
        assert not stray, (f"edges {self.e - k + 1}..{self.e}: {len(stray)} reg_rvalid pulse(s) with no read "
                           f"[{self.ctx}]")
        self._check_outputs()

    async def idle_until(self, t):
        """空闲到下一次驱动的访问在沿 t 被采样。"""
        assert t >= self.e + 1, f"idle_until({t}) but the next edge is {self.e + 1}"
        await self.idle(t - 1 - self.e)

    async def run(self, n, hi=0):
        """写 RUN；返回采样沿 W。"""
        await self.write(RUN, (hi << 32) | (n & M32))
        return self.e

    async def wait_done(self, limit=None):
        """像板上一样对 BUSY 做 poll，直到读到 0；上界 limit 次读。"""
        rem = self.m.rem
        if limit is None:
            limit = rem + 64
        # 长运行先跳到快结束（台架知道 W 和 N）
        if rem > 200:
            await self.idle(rem - 100)
        for _ in range(limit):
            v = await self.read(BUSY)
            if v == 0:
                return
        raise AssertionError(f"BUSY still 1 after {limit} reads [{self.ctx}]")

    async def config(self, P, D, en):
        for i in range(NCH):
            await self.write(ch_reg(i, OFF_PERIOD), P[i])
            await self.write(ch_reg(i, OFF_DUTY), D[i])
        await self.write(ENABLE, en)

    async def check_counts(self):
        """背靠背读回 8 个通道的 COUNT、HIGH_CYCLES、WRAPS（每个都和模型比对）。"""
        idxs = [ch_reg(i, off) for i in range(NCH) for off in (OFF_COUNT, OFF_HIGH, OFF_WRAPS)]
        return await self.reads(idxs)

    async def check_all(self):
        idxs = [RUN, BUSY, CLEAR, ENABLE] + [ch_reg(i, off) for i in range(NCH) for off in range(5)]
        return await self.reads(idxs)


async def new_bench(dut):
    b = Bench(dut)
    await b.start()
    await b.reset(4)
    return b
