"""gray_conv 的逐拍总线驱动和检查器（按 spec/architecture.md 第 4 节 R-1..R-8）。

每拍一次 cycle()：在 clk 下降沿驱动下一个上升沿（沿 k）要采样的输入，ReadOnly 后检查本拍的输出，
即沿 k-1 的读的应答（R-2：恰好 1 拍），再让参考模型走过沿 k：

- rst_n=0 的沿：状态清 0，读写都忽略（R-7）；
- 读：期望值取沿 k 之前的状态（R-3；同沿读写 R-4 不驱动）；
- 写：在沿 k 生效（R-1）。

输出检查（每一拍都做）：有待应答的读且本拍 rst_n=1 时，reg_rvalid 必须为 1、reg_rdata 等于期望；
否则 reg_rvalid、reg_rdata 都必须为 0（R-6、R-7 的门控）。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

import gray_ref as ref


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.model = ref.RoleModel()
        self.pending = None      # (addr, want, tag, edge) 沿 self.edge-1 的读
        self.edge = 0            # 已经建模的上升沿个数
        self.started = False
        self.on_response = None  # 回调 (tag, addr, value)：每个通过检查的读应答
        self.responses = 0
        self.rst_n = 0

    async def start(self):
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        Clock(d.clk, 10, unit="ns").start(start_high=False)

    async def cycle(self, rst_n=1, read=None, write=None, tag=None, expect=None, junk=None):
        """驱动沿 self.edge 的输入。read: 地址；write: (地址, 数据)；expect: 测试自带的字面期望值
        （先与参考模型比，再由检查器与 DUT 比）；junk: (addr, wdata) 在不读不写的拍里驱动到总线上。"""
        d = self.dut
        d.rst_n.value = rst_n
        if read is not None:
            d.reg_read.value = 1
            d.reg_write.value = 0
            d.reg_addr.value = read
        elif write is not None:
            d.reg_read.value = 0
            d.reg_write.value = 1
            d.reg_addr.value = write[0]
            d.reg_wdata.value = write[1] & ref.MASK64
        else:
            d.reg_read.value = 0
            d.reg_write.value = 0
            if junk is not None:
                d.reg_addr.value = junk[0] & ref.ADDR_MASK
                d.reg_wdata.value = junk[1] & ref.MASK64
        await ReadOnly()
        if self.started:
            self._check(rst_n)
        # 参考模型走过沿 self.edge
        if rst_n == 0:
            self.model.reset()
            self.pending = None
        else:
            self.pending = None
            if read is not None:
                want = self.model.read(read)
                if expect is not None:
                    assert want == expect, (
                        f"测试自身错误：参考模型 {ref.name(read)} = 0x{want:016x}，测试的字面期望 0x{expect:016x}")
                self.pending = (read, want, tag, self.edge)
            if write is not None:
                self.model.write(write[0], write[1])
        self.rst_n = rst_n
        self.started = True
        self.edge += 1
        await FallingEdge(d.clk)

    def _check(self, rst_n):
        d = self.dut
        rv_s, rd_s = d.reg_rvalid.value, d.reg_rdata.value
        assert rv_s.is_resolvable and rd_s.is_resolvable, (
            f"沿 {self.edge - 1} 之后那一拍：reg_rvalid={rv_s} reg_rdata={rd_s} 含 X/Z")
        rv, rd = int(rv_s), int(rd_s)
        p = self.pending
        if p is not None and rst_n == 1:
            addr, want, tag, e0 = p
            assert rv == 1, (
                f"沿 {e0} 读 {ref.name(addr)}(0x{addr:x}) 后的下一拍（沿 {e0}..{e0 + 1}）reg_rvalid=0，"
                f"R-2 要求恰好 1 拍应答（期望数据 0x{want:016x}，tag {tag}）")
            assert rd == want, (
                f"沿 {e0} 读 {ref.name(addr)}(0x{addr:x})：reg_rdata=0x{rd:016x}，参考模型期望 0x{want:016x}"
                f"（异或 0x{rd ^ want:016x}；tag {tag}；模型状态 B2G_IN=0x{self.model.b2g_in:016x} "
                f"G2B_IN=0x{self.model.g2b_in:016x} G=0x{self.model.cnt.value():08x}）")
            self.responses += 1
            if self.on_response is not None:
                self.on_response(tag, addr, rd)
        else:
            if p is not None:
                why = f"沿 {p[3]} 的读 {ref.name(p[0])} 的应答应因 rst_n=0 丢掉（R-7）"
            elif self.rst_n == 0 or rst_n == 0:
                why = "复位期间或复位沿之后（R-7）"
            else:
                why = f"沿 {self.edge - 1} 没有读（R-6）"
            assert rv == 0 and rd == 0, (
                f"沿 {self.edge - 1}..{self.edge} 那一拍 reg_rvalid={rv} reg_rdata=0x{rd:016x}，期望 0 和 0：{why}")

    # ---- 便捷操作，每个一拍 ----
    async def reset(self, n=3):
        for _ in range(n):
            await self.cycle(rst_n=0)

    async def write(self, addr, data):
        await self.cycle(write=(addr, data))

    async def read(self, addr, tag=None, expect=None):
        await self.cycle(read=addr, tag=tag, expect=expect)

    async def idle(self, n=1, junk=None):
        for _ in range(n):
            await self.cycle(junk=junk)

    async def flush(self):
        """再走两拍，让最后一个读的应答被检查。"""
        await self.idle(2)
