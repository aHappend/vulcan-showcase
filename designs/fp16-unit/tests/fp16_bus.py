"""fp16_unit 的 cocotb 台架公用部分（Verifier）。

只经顶层端口：clk、rst_n、reg_read、reg_write、reg_addr[17:0]、reg_wdata[63:0]（写），reg_rdata、reg_rvalid（读）。
时钟 10 ns。所有输入在上升沿后 7 ns（下降沿后 2 ns）改变，离开时钟沿，只用 Timer 推进：
在时刻 X 驱动的访问由下一个上升沿 E 采样，读的应答 reg_rvalid/reg_rdata 在 E 之后的一拍有效，
所以在 X+10 ns 读输出看到的正好是这次访问的应答（spec §2：读延迟 1 拍，rvalid 恰好一拍）。
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

from fp16_ref import (ADD, SUB, MUL, OPNAME, ID_VALUE, ref_fast, result_word, flag_str)

REG_ID, REG_OPERANDS, REG_CONTROL, REG_RESULT, REG_STATUS, REG_OPCOUNT = range(6)
REGNAME = {0: "ID", 1: "OPERANDS", 2: "CONTROL", 3: "RESULT", 4: "STATUS", 5: "OPCOUNT"}
MAX_POLLS = 64


def regname(addr):
    return REGNAME.get(addr, f"未定义地址 {addr:#x}")


def decode_result(w):
    r = w & 0xFFFF
    f = (w >> 16) & 0xF
    return (f"R={r:#06x} 标志={flag_str(f)} [23:20]={(w >> 20) & 0xF:#x} OPC={(w >> 24) & 7} "
            f"[31:27]={(w >> 27) & 0x1F:#x} A={(w >> 32) & 0xFFFF:#06x} B={(w >> 48) & 0xFFFF:#06x}")


async def start_and_reset(dut, cycles=5):
    """时钟 10 ns；rst_n 先为 1 两拍，再拉低 cycles 拍，然后释放；返回时处在上升沿后 7 ns。"""
    Clock(dut.clk, 10, unit="ns").start()
    dut.rst_n.value = 1
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    await FallingEdge(dut.clk)
    await Timer(2, unit="ns")
    await Timer(20, unit="ns")
    dut.rst_n.value = 0
    await Timer(10 * cycles, unit="ns")
    dut.rst_n.value = 1


class FastOps:
    """按 spec §4 的主机标准用法做一次次运算：写 OPERANDS，写 CONTROL，轮询 STATUS 直到 (STATUS & 7) == 2
    （最多 MAX_POLLS 次读），读 RESULT。第一次轮询在沿 t+5 采样，每次运算 8 拍、5 次 await。
    不依赖内部信号，结果整字逐位比对。"""

    def __init__(self, dut):
        self.dut = dut
        self.t10 = Timer(10, unit="ns")
        self.t40 = Timer(40, unit="ns")
        self.polls_extra = 0

    async def run(self, ops, expected, label, on_done=None):
        """ops：[(op, a, b)]；expected：每次的 RESULT 整字。返回比对通过的次数（失败即断言）。"""
        d = self.dut
        W, R, A, D = d.reg_write, d.reg_read, d.reg_addr, d.reg_wdata
        V, Q = d.reg_rvalid, d.reg_rdata
        t10, t40 = self.t10, self.t40
        n = 0
        for i, (op, a, b) in enumerate(ops):
            # X0：写 OPERANDS
            R.value = 0
            W.value = 1
            A.value = REG_OPERANDS
            D.value = (b << 16) | a
            await t10
            # X1：写 CONTROL（采样它的沿就是 spec 的沿 t）
            A.value = REG_CONTROL
            D.value = op
            await t10
            # X2：空闲到 X6
            W.value = 0
            await t40
            # X6：读 STATUS，在沿 t+5 采样
            R.value = 1
            A.value = REG_STATUS
            polls = 0
            while True:
                await t10
                if not int(V.value):
                    assert False, (
                        f"{label} 第 {i} 次运算（{OPNAME[op]} A={a:#06x} B={b:#06x}）：读 STATUS 后一拍 reg_rvalid=0，"
                        f"spec §2 要求读延迟恰好 1 拍")
                st = int(Q.value)
                polls += 1
                if (st & 7) == 2:
                    break
                assert polls < MAX_POLLS, (
                    f"{label} 第 {i} 次运算（{OPNAME[op]} A={a:#06x} B={b:#06x}）：轮询 STATUS {polls} 次仍未完成，"
                    f"最后一次读到 {st:#x}（期望 (STATUS & 7) == 0x2；spec §4 规定沿 t+5 起就是 0x2）")
            assert st == 2, (
                f"{label} 第 {i} 次运算（{OPNAME[op]} A={a:#06x} B={b:#06x}）：完成时 STATUS 读到 {st:#x}，"
                f"期望 0x2（BUSY=0 DONE=1 ERR=0，[63:3] 读 0）")
            self.polls_extra += polls - 1
            # X7：读 RESULT
            A.value = REG_RESULT
            await t10
            if not int(V.value):
                assert False, (
                    f"{label} 第 {i} 次运算（{OPNAME[op]} A={a:#06x} B={b:#06x}）：读 RESULT 后一拍 reg_rvalid=0，"
                    f"spec §2 要求读延迟恰好 1 拍")
            got = int(Q.value)
            want = expected[i]
            assert got == want, (
                f"{label} 第 {i} 次运算 {OPNAME[op]} A={a:#06x} B={b:#06x}：RESULT 读到 {got:#018x}（{decode_result(got)}），"
                f"参考模型期望 {want:#018x}（{decode_result(want)}）")
            n += 1
            if on_done is not None:
                on_done(i)
        R.value = 0
        W.value = 0
        await t10
        return n


def expected_words(ops):
    out = []
    for op, a, b in ops:
        r, f = ref_fast(op, a, b)
        out.append(result_word(op, a, b, r, f))
    return out


# ---------------------------------------------------------------- 逐拍的寄存器模型（REGS）

class RegModel:
    """spec §2–§4 的逐沿模型：edge() 给出这一沿的读应该返回的值（沿前的值），再按规则更新。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.ops = 0
        self.ctrl = 0
        self.cnt = 0
        self.done = 0
        self.err = 0
        self.result = 0
        self.opcount = 0
        self.lat = None
        self.accepted = 0
        self.rejected = 0
        self.ignored_busy = 0
        self.completed = 0

    @property
    def busy(self):
        return 1 if self.cnt > 0 else 0

    def status(self):
        return self.busy | (self.done << 1) | (self.err << 2)

    def read(self, addr):
        if addr == REG_ID:
            return ID_VALUE
        if addr == REG_OPERANDS:
            return self.ops
        if addr == REG_CONTROL:
            return self.ctrl
        if addr == REG_RESULT:
            return self.result
        if addr == REG_STATUS:
            return self.status()
        if addr == REG_OPCOUNT:
            return self.opcount
        return 0

    def edge(self, read, write, addr, wdata, rst):
        """返回期望的读应答（None：这一沿不应有应答）和这一沿发生了什么（文字）。"""
        if rst:
            self.reset()
            return None, "复位"
        resp = self.read(addr) if read else None
        what = []
        busy_pre = self.cnt > 0
        if self.cnt > 0:
            self.cnt -= 1
            if self.cnt == 0:
                op, a, b = self.lat
                r, f = ref_fast(op, a, b)
                self.result = result_word(op, a, b, r, f)
                self.done = 1
                self.completed += 1
                what.append("完成")
        if write:
            if addr == REG_OPERANDS:
                self.ops = wdata & 0xFFFFFFFF
            elif addr == REG_CONTROL:
                opc = wdata & 7
                if busy_pre:
                    self.ignored_busy += 1
                    what.append("忙时 CONTROL 写被忽略")
                elif opc in (ADD, SUB, MUL):
                    self.ctrl = opc
                    self.cnt = 4
                    self.done = 0
                    self.err = 0
                    self.opcount = (self.opcount + 1) & 0xFFFFFFFF
                    self.lat = (opc, self.ops & 0xFFFF, (self.ops >> 16) & 0xFFFF)
                    self.accepted += 1
                    what.append(f"接受启动 {OPNAME[opc]}")
                else:
                    self.ctrl = opc
                    self.err = 1
                    self.rejected += 1
                    what.append(f"拒绝未定义操作码 {opc}")
        return resp, "，".join(what)


class Cycles:
    """逐拍驱动，并对每一拍的应答按 RegModel 检查：读之后恰好一拍 rvalid=1 且 rdata 是期望值，其余拍 rvalid=0。"""

    def __init__(self, dut):
        self.dut = dut
        self.m = RegModel()
        self.cycle = 0
        self.t10 = Timer(10, unit="ns")
        self.reads = 0
        self.checked = True

    async def step(self, addr=0, read=False, write=None, rst=False, why=""):
        d = self.dut
        d.rst_n.value = 0 if rst else 1
        d.reg_read.value = 1 if read else 0
        d.reg_write.value = 1 if write is not None else 0
        d.reg_addr.value = addr
        d.reg_wdata.value = write if write is not None else 0
        pre = f"沿前 STATUS={self.m.status():#x} 忙剩余={self.m.cnt}"
        want, what = self.m.edge(read, write is not None, addr, write or 0, rst)
        await self.t10
        self.cycle += 1
        v = int(d.reg_rvalid.value)
        acc = ("复位拍" if rst else
               (f"读 {regname(addr)}" if read else "") + ("+" if read and write is not None else "") +
               (f"写 {regname(addr)}={write:#x}" if write is not None else "") or "空闲")
        ctx = f"第 {self.cycle} 拍（{acc}；{pre}；{what or '无事件'}{'；' + why if why else ''}）"
        if want is None:
            assert v == 0, f"{ctx}：这一拍没有被采样的读，reg_rvalid 却为 1（spec §2：rvalid 只在读后恰好一拍为高）"
            return None
        assert v == 1, f"{ctx}：读后一拍 reg_rvalid=0（spec §2：读延迟恰好 1 拍）"
        got = int(d.reg_rdata.value)
        self.reads += 1
        if addr == REG_RESULT:
            assert got == want, (f"{ctx}：RESULT 读到 {got:#018x}（{decode_result(got)}），"
                                 f"期望 {want:#018x}（{decode_result(want)}）")
        else:
            assert got == want, f"{ctx}：{regname(addr)} 读到 {got:#x}，期望 {want:#x}"
        return got

    async def rd(self, addr, why=""):
        return await self.step(addr, read=True, why=why)

    async def wr(self, addr, data, why=""):
        return await self.step(addr, write=data, why=why)

    async def idle(self, n=1, why=""):
        for _ in range(n):
            await self.step(why=why)
