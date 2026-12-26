"""shifter32 顶层（softreg role）的总线台架：每拍只等一个 FallingEdge。

时钟 10 ns，start_high=False：第 e 个上升沿在 t = 10e - 5 ns。
每一拍：在下降沿之后驱动下一个上升沿要采样的输入；到下一个下降沿时，刚过去的上升沿 e 已经采样了这些输入，
寄存器输出（reg_rvalid、reg_rdata）就是沿 e 之后的值。于是在这个下降沿：
  1. 复位沿（rst_n 在沿 e 为 0）：要求 reg_rvalid=0，丢掉在途的读，模型寄存器清 0（spec §5）；
  2. 否则核对读应答：strict 模式按 spec §4 要求“沿 j 的读恰好在沿 j+2 之后 rvalid=1 一拍”，
     非 strict 模式按请求顺序配对、不假定延迟，只要求 1023 拍内应答；
  3. 沿 e 的读请求取模型此刻的快照作为期望（反映沿 < e 的全部写入）；
  4. 沿 e 的写在模型里生效。
所以“读之后的写不影响这次读”“读紧跟写也看到写”都由快照的时刻保证。
"""

from collections import deque

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from shifter_ref import ID_VALUE, MASK32, OPS, shift

A, B, SHAMT, OPC, RESULT, ID = 0, 1, 2, 3, 4, 7
ADDR_MASK = 0x3FFFF
NAMES = {0: "OP_A", 1: "OP_B", 2: "SHAMT", 3: "OPCODE", 4: "RESULT", 7: "ID"}
PERIOD_NS = 10


def reg_name(addr: int) -> str:
    return NAMES.get(addr, f"undefined[0x{addr:05x}]")


def op_name(op: int) -> str:
    return OPS[op] if op < 6 else f"undef{op}"


class RegModel:
    """spec §3 的寄存器映射。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.a = self.b = self.s = self.op = 0

    def write(self, addr: int, wd: int):
        if addr == A:
            self.a = wd & MASK32
        elif addr == B:
            self.b = wd & MASK32
        elif addr == SHAMT:
            self.s = wd & 0x1F
        elif addr == OPC:
            self.op = wd & 0x7
        # RESULT、ID、其余索引：写无效

    def read(self, addr: int) -> int:
        if addr == A:
            return self.a
        if addr == B:
            return self.b
        if addr == SHAMT:
            return self.s
        if addr == OPC:
            return self.op
        if addr == RESULT:
            return shift(self.op, self.a, self.b, self.s)
        if addr == ID:
            return ID_VALUE
        return 0

    def state(self):
        return (self.op, self.s, self.a, self.b)


def fmt_state(st) -> str:
    op, s, a, b = st
    return f"OPCODE={op}({op_name(op)}) SHAMT={s} OP_A=0x{a:08x} OP_B=0x{b:08x}"


class Bench:
    def __init__(self, dut, strict: bool, timeout: int = 1023):
        self.dut = dut
        self.strict = strict
        self.timeout = timeout
        self.model = RegModel()
        self.pending = deque()  # (edge, addr, want, state, note)
        self.edge = 0
        self.answered = 0
        self.last = {}
        self.h = {
            "rst_n": dut.rst_n,
            "reg_read": dut.reg_read,
            "reg_write": dut.reg_write,
            "reg_addr": dut.reg_addr,
            "reg_wdata": dut.reg_wdata,
        }
        self.rvalid = dut.reg_rvalid
        self.rdata = dut.reg_rdata
        self.fe = FallingEdge(dut.clk)
        # 访问模式的统计
        self.prev_access = None  # 上一拍的访问：'R'、'W' 或 None
        self.read_after_write = 0  # 读的前一拍是写
        self.write_after_read = 0  # 写的前一拍是读
        self.read_after_read = 0  # 读的前一拍是读

    def _set(self, name, val):
        if self.last.get(name) != val:
            self.h[name].value = val
            self.last[name] = val

    def start(self):
        for name in ("reg_read", "reg_write", "reg_addr", "reg_wdata"):
            self._set(name, 0)
        self._set("rst_n", 0)
        Clock(self.dut.clk, PERIOD_NS, unit="ns").start(start_high=False)

    def t_ns(self, e):
        return PERIOD_NS * e - PERIOD_NS // 2

    async def step(self, rst_n=1, read=0, write=0, addr=0, wdata=0, expect=None, note=""):
        self._set("rst_n", rst_n)
        self._set("reg_read", read)
        self._set("reg_write", write)
        if read or write:
            self._set("reg_addr", addr)
        if write:
            self._set("reg_wdata", wdata)
        await self.fe
        self._process(rst_n, read, write, addr, wdata, expect, note)

    def _process(self, rst_n, read, write, addr, wdata, expect, note):
        self.edge += 1
        e = self.edge
        rv = int(self.rvalid.value)
        if not rst_n:
            assert rv == 0, (
                f"edge {e} (t={self.t_ns(e)} ns): rst_n=0 sampled at this edge, reg_rvalid={rv}, "
                f"want 0 from the reset edge on (spec §5)"
            )
            self.pending.clear()
            self.model.reset()
            self.prev_access = None
            return
        p = self.pending
        if self.strict:
            due = bool(p) and p[0][0] == e - 2
            if rv != due:
                if due:
                    j, a_, _, _, n_ = p[0]
                    raise AssertionError(
                        f"edge {e} (t={self.t_ns(e)} ns): read of {reg_name(a_)} (reg_addr 0x{a_:05x}) "
                        f"requested at edge {j}: reg_rvalid=0 after edge {e}, want 1 exactly 2 edges after "
                        f"the request (spec §4) {n_}"
                    )
                last_req = f"; oldest pending read requested at edge {p[0][0]}" if p else "; no read pending"
                raise AssertionError(
                    f"edge {e} (t={self.t_ns(e)} ns): reg_rvalid=1 with no read requested at edge {e - 2} "
                    f"(spec §4: a read at edge j is answered right after edge j+2, once){last_req}"
                )
        elif rv and not p:
            raise AssertionError(
                f"edge {e} (t={self.t_ns(e)} ns): reg_rvalid=1 with no read pending (a second answer, "
                f"or an answer to a read made during reset or before it)"
            )
        if rv:
            j, a_, want, st, n_ = p.popleft()
            got = int(self.rdata.value)
            if got != want:
                raise AssertionError(
                    f"edge {e} (t={self.t_ns(e)} ns): read of {reg_name(a_)} (reg_addr 0x{a_:05x}) requested "
                    f"at edge {j}: reg_rdata 0x{got:016x}, want 0x{want:016x}; registers as written before "
                    f"edge {j}: {fmt_state(st)} {n_}"
                )
            self.answered += 1
        if p and e - p[0][0] > self.timeout:
            j, a_, _, _, n_ = p[0]
            raise AssertionError(
                f"edge {e} (t={self.t_ns(e)} ns): read of {reg_name(a_)} requested at edge {j} not answered "
                f"within {self.timeout} cycles {n_}"
            )
        if read:
            want = self.model.read(addr)
            if expect is not None:
                assert expect == want, (
                    f"test bench error: literal expectation 0x{expect:x} for {reg_name(addr)} differs from "
                    f"the reference model's 0x{want:x} ({fmt_state(self.model.state())})"
                )
            p.append((e, addr, want, self.model.state(), note))
            if self.prev_access == "W":
                self.read_after_write += 1
            elif self.prev_access == "R":
                self.read_after_read += 1
            self.prev_access = "R"
        elif write:
            if self.prev_access == "R":
                self.write_after_read += 1
            self.model.write(addr, wdata)
            self.prev_access = "W"
        else:
            self.prev_access = None

    # 便捷操作
    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def write(self, addr, data):
        await self.step(write=1, addr=addr, wdata=data)

    async def read(self, addr, expect=None, note=""):
        await self.step(read=1, addr=addr, expect=expect, note=note)

    async def reset(self, n, rng=None):
        """rst_n 为 0 共 n 拍；给了 rng 就在复位拍里随机发读写（应被忽略，spec §5）。"""
        for _ in range(n):
            if rng is not None and rng.random() < 0.7:
                if rng.random() < 0.5:
                    await self.step(rst_n=0, write=1, addr=rng.randrange(8), wdata=rng.getrandbits(64))
                else:
                    await self.step(rst_n=0, read=1, addr=rng.randrange(8))
            else:
                await self.step(rst_n=0)

    async def drain(self, limit=1100):
        n = 0
        while self.pending:
            await self.step()
            n += 1
            assert n <= limit, f"edge {self.edge}: {len(self.pending)} reads still not answered after {limit} idle cycles"
