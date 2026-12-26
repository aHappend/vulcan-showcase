"""softreg 寄存器总线驱动（cocotb），只经顶层端口。

时间基准：在 clk 下降沿驱动输入，由下一个上升沿采样；再到下一个下降沿检查该沿之后那个周期的 reg_rvalid / reg_rdata。
每次访问占一个周期，可以背靠背。每个周期都检查 reg_rvalid：
  上一沿采样到 reg_read=1 且 rst_n=1 → 本周期 reg_rvalid 必须为 1（读应答延迟固定 1 拍，spec 4.3），并取 reg_rdata；
  否则 → reg_rvalid 必须为 0（不多应答、复位沿上的读不应答，spec 4.1/4.3）。
reg_rvalid=0 的周期不看 reg_rdata（spec 4.3）。
沿号 edge：本驱动开始以来上升沿的序号，每条失败消息都带上沿号和仿真时间。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge
from cocotb.utils import get_sim_time

KEY_HI, KEY_LO, DATA_IN, CTRL, STATUS, RESULT = 0, 1, 2, 3, 4, 5
ST_BUSY, ST_DONE = 0x1, 0x2
M64 = (1 << 64) - 1
POLL_LIMIT = 200  # 每次等 DONE 的轮询上限（拍），spec 6.1


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.edge = 0          # 下一次驱动将被哪个上升沿采样
        self.started = False

    async def start(self):
        d = self.dut
        Clock(d.clk, 10, unit="ns").start()
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        await FallingEdge(d.clk)
        self.started = True

    def where(self, edge=None):
        e = self.edge if edge is None else edge
        return f"沿 {e}（{get_sim_time('ns'):.0f} ns）"

    async def step(self, rst_n=1, read=0, write=0, addr=0, wdata=0):
        """驱动一个周期；返回 (采样沿号, 读数据或 None)。"""
        d = self.dut
        d.rst_n.value = rst_n
        d.reg_read.value = read
        d.reg_write.value = write
        d.reg_addr.value = addr & 0x3FFFF
        d.reg_wdata.value = wdata & M64
        e = self.edge
        await FallingEdge(d.clk)
        self.edge += 1
        rv = d.reg_rvalid.value
        assert rv.is_resolvable, f"{self.where(e)} 之后：reg_rvalid 为 {rv}（X/Z），应为 0 或 1"
        rv = int(rv)
        want = 1 if (read and rst_n) else 0
        if want:
            assert rv == 1, (f"沿 {e} 采样到读 addr={addr:#x}，下一个周期 reg_rvalid 应为 1，得 0"
                             f"（读应答延迟应固定 1 拍）")
            rd = d.reg_rdata.value
            assert rd.is_resolvable, f"沿 {e} 读 addr={addr:#x}：reg_rdata 为 {rd}（X/Z）"
            return e, int(rd)
        if read and not rst_n:
            assert rv == 0, f"沿 {e} 采样到 rst_n=0 且 reg_read=1：该沿之后 reg_rvalid 应为 0（复位沿上的读不应答），得 1"
        else:
            assert rv == 0, (f"沿 {e} 没有读（{'写 addr=%#x' % addr if write else '空闲'}，rst_n={rst_n}），"
                             f"其后周期 reg_rvalid 应为 0，得 1（多余应答）")
        return e, None

    async def write(self, addr, data):
        e, _ = await self.step(write=1, addr=addr, wdata=data)
        return e

    async def read(self, addr):
        return await self.step(read=1, addr=addr)

    async def expect(self, addr, want, what=""):
        e, v = await self.read(addr)
        assert v == want, f"沿 {e} 读 {what or 'addr=%#x' % addr}：得 {v:#018x}，应为 {want:#018x}"
        return e, v

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def reset(self, cycles=3, read_addr=None, write=None):
        """rst_n=0 保持 cycles 拍；可在复位拍上同时发读（不应答）或写（被忽略）。"""
        for i in range(cycles):
            if write is not None and i == 0:
                await self.step(rst_n=0, write=1, addr=write[0], wdata=write[1])
            elif read_addr is not None:
                await self.step(rst_n=0, read=1, addr=read_addr)
            else:
                await self.step(rst_n=0)

    async def start_op(self, key_hi, key_lo, data, mode, ctrl=None):
        """写 KEY_HI、KEY_LO、DATA_IN、CTRL；返回 CTRL 写的采样沿 t0。"""
        await self.write(KEY_HI, key_hi)
        await self.write(KEY_LO, key_lo)
        await self.write(DATA_IN, data)
        return await self.write(CTRL, ctrl if ctrl is not None else (0x1 | (mode << 1)))

    async def wait_done(self, t0, what="", n_expect=None):
        """从 t0+1 起每拍读 STATUS：未完成时必须恰为 0x1（BUSY=1、DONE=0），第一次读到 0x2 即完成。
        返回 N（t0 到第一次读出 DONE=1 的读采样沿的拍数，spec 4.5）。上限 POLL_LIMIT 拍。"""
        for _ in range(POLL_LIMIT):
            e, s = await self.read(STATUS)
            k = e - t0
            if s == ST_DONE:
                if n_expect is not None:
                    assert k == n_expect, f"{what}：沿 {e}（t0+{k}）才读到 DONE，N 应固定为 {n_expect}"
                return k
            assert s == ST_BUSY, (f"{what}：启动沿 t0={t0} 之后第 {k} 拍（沿 {e}）读 STATUS 得 {s:#x}，"
                                  f"运算中应为 0x1（BUSY=1、DONE=0），完成后应为 0x2")
            if n_expect is not None:
                assert k < n_expect, f"{what}：沿 {e}（t0+{k}）STATUS 仍为 0x1，N 应固定为 {n_expect}"
        raise AssertionError(f"{what}：启动沿 t0={t0} 之后 {POLL_LIMIT} 拍 STATUS 仍未读到 DONE（0x2）")

    async def op(self, key_hi, key_lo, data, mode, what="", n_expect=None):
        """完整一次运算：写入、启动、等 DONE、读 RESULT。返回 (RESULT, N)。"""
        t0 = await self.start_op(key_hi, key_lo, data, mode)
        n = await self.wait_done(t0, what, n_expect)
        _, r = await self.read(RESULT)
        return r, n
