"""muldiv32（softreg shell）的 cocotb 测试：全部经寄存器总线端口驱动，不读内部信号。

依据：合同（FUNC、SPECIAL、HANDSHAKE、REGS、LATENCY）和 spec/architecture.md 的 R-1..R-14。

台架（每个 clk 上升沿 e 一步）：在 e 之前的下降沿驱动输入，ReadOnly 采样 reg_rvalid/reg_rdata
（即沿 e 将采到的输出），再让模型处理沿 e：复位优先；读取得"沿 e 之前"的状态（R-3）；写在沿 e 生效（R-4）。
读应答按序配对（每个 rvalid 配最早的未应答读），不假定读延迟；读延迟 = 1（R-1）和 rvalid=0 时
rdata=0（R-2）只在 test_regs 里断言。没有对应读的 rvalid 判为多余应答；1023 拍未应答判超时。

运算的完成沿 tc 事先不知道（延迟随数据变化）。模型为当前运算保存 tc 的范围 [lo, hi]：
启动沿 t0 之后 lo = t0+1（R-8）；读 STATUS/RESULT/OPS_DONE 看到"未完成"说明 tc ≥ 读的沿，
看到"已完成"说明 tc ≤ 读的沿 − 1（R-3、R-11：BUSY/DONE/RESULT/OPS_DONE 同沿翻转）。范围为空即失败。
忙时写 CMD（R-9）只有在模型能确定"沿 t 之前仍忙"时才算确定被拒；测试在其余时刻写 CMD 时声明预期
（refused / accepted），模型把它作为对 tc 的约束，之后的读会验证它。
"""

import random
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

import muldiv_ref as M

METRICS = {}

ID_CONST = 0x4D554C4449563332
R_ID, R_OPA, R_OPB, R_CMD, R_STATUS, R_RESULT, R_OPS_DONE, R_OPS_REFUSED = range(8)
REG_NAMES = ["ID", "OPA", "OPB", "CMD", "STATUS", "RESULT", "OPS_DONE", "OPS_REFUSED"]
READ_TIMEOUT = 1023
POLL_LIMIT = 1000          # 一次运算等 DONE 的上限（拍），远大于合同的 64
M64 = (1 << 64) - 1
MASK = M.MASK


def rname(a):
    return REG_NAMES[a] if a < 8 else f"未定义索引 {a:#07x}"


# ---------------------------------------------------------------------------
# 寄存器级模型
# ---------------------------------------------------------------------------

class Op:
    def __init__(self, t0, opcode, a, b, res):
        self.t0, self.opcode, self.a, self.b, self.res = t0, opcode, a, b, res
        self.lo = t0 + 1           # R-8：沿 t0+1 的读还看到 BUSY=1，所以 tc ≥ t0+1
        self.hi = None             # 未知
        self.why_lo = f"沿 {t0} 启动（R-8：沿 {t0 + 1} 的读应看到 BUSY=1）"
        self.why_hi = ""

    def done_by(self, t):
        """沿 ≤ t 时是否已完成：True / False / None（还不能确定）。"""
        if self.hi is not None and self.hi <= t:
            return True
        if self.lo > t:
            return False
        return None

    def desc(self):
        return (f"{M.OPS[self.opcode]}(OPA={self.a:#010x}, OPB={self.b:#010x}) 于沿 {self.t0} 启动，"
                f"期望结果 {self.res:#010x}")


class Model:
    def __init__(self):
        self.valid = False
        self.override = None
        self.reset()

    def reset(self):
        self.opa = 0
        self.opb = 0
        self.cmd = 0
        self.refused = 0
        self.base_result = 0      # 当前运算完成前 RESULT 的值
        self.base_done = 0        # 当前运算完成前 OPS_DONE 的值
        self.cur = None           # 复位后最后一次被接受的运算

    def bound(self, op, lo=None, hi=None, why=""):
        if lo is not None and lo > op.lo:
            op.lo, op.why_lo = lo, why
        if hi is not None and (op.hi is None or hi < op.hi):
            op.hi, op.why_hi = hi, why
        if op.hi is not None and op.lo > op.hi:
            raise AssertionError(
                f"STATUS/RESULT/OPS_DONE/CMD 前后矛盾：运算 {op.desc()}；"
                f"[{op.why_lo}] 要求完成沿 ≥ {op.lo}，[{op.why_hi}] 要求完成沿 ≤ {op.hi}")

    def read_expect(self, addr):
        """沿 e 采到的读的期望：(未完成时的值, 已完成时的值, 运算)；运算为 None 时只看第一个。"""
        if addr == R_ID:
            return (ID_CONST, None, None)
        if addr == R_OPA:
            return (self.opa, None, None)
        if addr == R_OPB:
            return (self.opb, None, None)
        if addr == R_CMD:
            return (self.cmd, None, None)
        if addr == R_OPS_REFUSED:
            return (self.refused, None, None)
        if addr in (R_STATUS, R_RESULT, R_OPS_DONE):
            if self.cur is None:
                v = {R_STATUS: 0, R_RESULT: self.base_result, R_OPS_DONE: self.base_done}[addr]
                return (v, None, None)
            nd = {R_STATUS: 0x1, R_RESULT: self.base_result, R_OPS_DONE: self.base_done}[addr]
            dn = {R_STATUS: 0x2, R_RESULT: self.cur.res, R_OPS_DONE: (self.base_done + 1) & M64}[addr]
            return (nd, dn, self.cur)
        return (0, None, None)     # R-6：8..0x3FFFF 读 0

    def write(self, e, addr, data, hint):
        """沿 e 的写；返回 'accepted' / 'refused' / None。"""
        if addr == R_OPA:
            self.opa = data & MASK
        elif addr == R_OPB:
            self.opb = data & MASK
        elif addr == R_CMD:
            cur = self.cur
            if cur is not None:
                st = cur.done_by(e - 1)
                if st is None:
                    if hint is None:
                        raise AssertionError(
                            f"测试台错误：沿 {e} 写 CMD 时不能确定 {cur.desc()} 是否已完成，测试也没有声明预期")
                    if hint == "refused":
                        self.bound(cur, lo=e, why=f"测试预期沿 {e} 的 CMD 写被拒（沿 {e} 之前仍 BUSY）")
                        st = False
                    else:
                        self.bound(cur, hi=e - 1, why=f"测试预期沿 {e} 的 CMD 写被接受（沿 {e} 之前已 DONE）")
                        st = True
                elif hint is not None and (hint == "refused") != (st is False):
                    raise AssertionError(f"测试台错误：沿 {e} 的 CMD 写预期 {hint}，但模型已确定相反")
                if st is False:
                    self.refused = (self.refused + 1) & M64
                    return "refused"
                self.base_result = cur.res
                self.base_done = (self.base_done + 1) & M64
            opcode = data & 7
            res = self.override if self.override is not None else M.ref(opcode, self.opa, self.opb)
            self.override = None
            self.cur = Op(e, opcode, self.opa, self.opb, res)
            self.cmd = opcode
            return "accepted"
        return None                # 只读寄存器和未定义索引：不起作用（R-6）


# ---------------------------------------------------------------------------
# 逐拍总线驱动 + 按序配对检查
# ---------------------------------------------------------------------------

class Read:
    __slots__ = ("t", "addr", "exp", "value", "lat", "check", "ctx")

    def __init__(self, t, addr, exp, ctx, check):
        self.t, self.addr, self.exp, self.ctx, self.check = t, addr, exp, ctx, check
        self.value = None
        self.lat = None


def _val(sig, what, e):
    v = sig.value
    if not v.is_resolvable:
        raise AssertionError(f"沿 {e}：{what} 不是确定值（{v}）")
    return int(v)


class Bus:
    def __init__(self, dut, strict=False, seed=1):
        self.dut = dut
        self.m = Model()
        self.t = 0
        self.pending = deque()
        self.strict = strict
        self.lat = []
        self.rng = random.Random(seed)      # 空闲拍上 reg_addr/reg_wdata 的杂值
        self.last_rd = -10
        self.ctx = ""
        self.dropped = 0
        self.answered = 0

    def where(self, e):
        return f"沿 {e}（{e * 10 + 5} ns 附近）"

    async def step(self, rd=None, wr=None, rst=False, hint=None, check=None):
        e = self.t
        d = self.dut
        await FallingEdge(d.clk)
        d.rst_n.value = 0 if rst else 1
        if rd is not None:
            d.reg_read.value = 1
            d.reg_write.value = 0
            d.reg_addr.value = rd
            d.reg_wdata.value = self.rng.getrandbits(64)
        elif wr is not None:
            d.reg_read.value = 0
            d.reg_write.value = 1
            d.reg_addr.value = wr[0]
            d.reg_wdata.value = wr[1] & M64
        else:
            d.reg_read.value = 0
            d.reg_write.value = 0
            d.reg_addr.value = self.rng.getrandbits(18)
            d.reg_wdata.value = self.rng.getrandbits(64)
        await ReadOnly()
        if self.m.valid:
            self._observe(e)
        rec = None
        if rst:
            self.dropped += len(self.pending)
            self.pending.clear()
            self.m.reset()
            self.m.valid = True
        elif self.m.valid:
            if rd is not None:
                rec = Read(e, rd, self.m.read_expect(rd), self.ctx, check)
                self.pending.append(rec)
                self.last_rd = e
            elif wr is not None:
                self.m.write(e, wr[0], wr[1], hint)
        self.t = e + 1
        return rec

    def _observe(self, e):
        d = self.dut
        rv = _val(d.reg_rvalid, "reg_rvalid", e)
        rdata = _val(d.reg_rdata, "reg_rdata", e)
        if rv:
            if not self.pending:
                raise AssertionError(
                    f"{self.where(e)}：reg_rvalid=1 但没有未应答的读（多余的应答，reg_rdata={rdata:#018x}）；{self.ctx}")
            rec = self.pending.popleft()
            rec.lat = e - rec.t
            rec.value = rdata
            self.lat.append(rec.lat)
            self.answered += 1
            self._check(rec, rdata)
        elif self.strict and rdata != 0:
            raise AssertionError(f"{self.where(e)}：reg_rvalid=0 时 reg_rdata={rdata:#018x}，R-2 要求为 0；{self.ctx}")
        if self.pending and e - self.pending[0].t > READ_TIMEOUT:
            r = self.pending[0]
            raise AssertionError(
                f"沿 {r.t} 发出的读 {rname(r.addr)} 在 {READ_TIMEOUT} 拍内没有应答（到沿 {e}）；{r.ctx}")

    def _check(self, rec, got):
        nd, dn, op = rec.exp
        head = f"沿 {rec.t} 发出的读 {rname(rec.addr)} 得 {got:#018x}"
        if op is None:
            want = nd
        else:
            st = op.done_by(rec.t - 1)
            if st is True:
                want = dn
            elif st is False:
                want = nd
            else:
                if got == dn and got != nd:
                    self.m.bound(op, hi=rec.t - 1, why=f"{head}（已完成）")
                    want = dn
                elif got == nd and got != dn:
                    self.m.bound(op, lo=rec.t, why=f"{head}（未完成）")
                    want = nd
                elif got == nd:
                    want = nd
                else:
                    raise AssertionError(
                        f"{head}，期望 {nd:#018x}（运算未完成）或 {dn:#018x}（已完成）；运算 {op.desc()}；{rec.ctx}")
            if got != want:
                state = "已完成" if st else "未完成"
                raise AssertionError(
                    f"{head}，期望 {want:#018x}（此时运算应{state}：完成沿已知在 [{op.lo}, {op.hi}] 内）；"
                    f"运算 {op.desc()}；{rec.ctx}")
        if op is None and got != want:
            raise AssertionError(f"{head}，期望 {want:#018x}；{rec.ctx}")
        if rec.check is not None:
            rec.check(rec, got)

    # ---- 便捷操作 ----
    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def write(self, addr, data, hint=None):
        await self.step(wr=(addr, data), hint=hint)
        return self.t - 1

    async def read(self, addr, check=None):
        return await self.step(rd=addr, check=check)

    async def drain(self):
        n = 0
        while self.pending:
            await self.step()
            n += 1
            assert n <= READ_TIMEOUT + 2, f"读应答排空超过 {READ_TIMEOUT + 2} 拍；{self.ctx}"

    async def reset(self, n=4, accesses=None):
        """复位 n 拍；accesses[i] 为第 i 个复位沿上的 ('r', addr) / ('w', addr, data) / None。"""
        if self.last_rd == self.t - 1:
            await self.step()          # R-7：不在 rst_n 拉低前的那一拍发读
        for i in range(n):
            acc = accesses[i] if accesses and i < len(accesses) else None
            if acc is None:
                await self.step(rst=True)
            elif acc[0] == "r":
                await self.step(rst=True, rd=acc[1])
            else:
                await self.step(rst=True, wr=(acc[1], acc[2]))

    async def read_value(self, addr):
        rec = await self.read(addr)
        await self.drain()
        return rec.value

    async def start_op(self, opcode, a, b, wdata_hi=(0, 0, 0), expect=None, order="ab"):
        """写 OPA、OPB，再写 CMD；返回 CMD 写被采样的沿 t0。wdata_hi 是三次写的 [63:32]（或 CMD 的 [63:3]）杂值。"""
        ha, hb, hc = wdata_hi
        wa = (R_OPA, (ha << 32) | (a & MASK))
        wb = (R_OPB, (hb << 32) | (b & MASK))
        for w in ((wa, wb) if order == "ab" else (wb, wa)):
            await self.write(*w)
        self.m.override = expect
        t0 = await self.write(R_CMD, ((hc << 3) | opcode) & M64)
        assert self.m.cur is not None and self.m.cur.t0 == t0, "测试台错误：start_op 的 CMD 写没有被模型接受"
        return t0

    async def poll_done(self, limit=POLL_LIMIT):
        """从下一拍起每拍读一次 STATUS，直到某次应答 DONE=1；返回那次读被采样的沿 tr。"""
        start = self.t
        recs = []
        k = 0
        while True:
            recs.append(await self.read(R_STATUS))
            while k < len(recs) and recs[k].value is not None:
                if recs[k].value & 0x2:
                    return recs[k].t
                k += 1
            if self.t - start > limit:
                last = next((r.value for r in reversed(recs) if r.value is not None), None)
                raise AssertionError(
                    f"沿 {start} 起每拍读 STATUS，{limit} 拍内没有读到 DONE=1（最后读到 "
                    f"{'无应答' if last is None else hex(last)}）；"
                    f"{self.m.cur.desc() if self.m.cur else '无运算'}；{self.ctx}")


def expect_eq(want, what):
    def chk(rec, got):
        assert got == want, f"{what}：沿 {rec.t} 读 {rname(rec.addr)} 得 {got:#018x}，期望 {want:#018x}；{rec.ctx}"
    return chk


async def setup(dut, strict=False, seed=1):
    dut.rst_n.value = 1
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    Clock(dut.clk, 10, unit="ns").start(start_high=False)
    bus = Bus(dut, strict=strict, seed=seed)
    await bus.idle(2)              # 复位前：模型状态未知，不检查
    await bus.reset(5)
    return bus


# ---------------------------------------------------------------------------
# FUNC 的运算集合（固定种子，数量固定，见 notes/test-plan.md）
# ---------------------------------------------------------------------------

N_RANDOM = 12000
N_DIV_BITS_EACH = 25


def _divisor(rng, op, s, j):
    signed = op in M.SIGNED_DIV_OPS
    k = j % 9
    if k == 0:
        return rng.getrandbits(32)
    if k == 1:
        v = M.value_with_bits(rng, rng.randrange(1, 33))
    elif k == 2:
        v = rng.randrange(1, 16)
    elif k == 3:
        return 0
    elif k == 4:
        return 1
    elif k == 5:
        return MASK
    elif k == 6:
        v = M.value_with_bits(rng, max(1, min(31 if signed else 32, s)))
    elif k == 7:
        v = M.value_with_bits(rng, max(1, min(31 if signed else 32, s + 1)))
    else:
        v = M.value_with_bits(rng, max(1, min(31 if signed else 32, s // 2 + 1)))
    if signed and rng.random() < 0.5:
        v = (-v) & MASK
    return v & MASK


def func_ops():
    ops = []
    bset = M.boundary_set()
    for op in range(8):
        for a in bset:
            for b in bset:
                ops.append(("boundary", op, a, b))
    rng = random.Random(0xF0C1)
    for op in M.DIV_OPS:
        for s in range(33):
            for j in range(N_DIV_BITS_EACH):
                if op in M.SIGNED_DIV_OPS:
                    a = M.signed_with_magnitude_bits(rng, s)
                else:
                    a = M.value_with_bits(rng, s)
                assert M.dividend_bits(op, a) == s
                ops.append((f"div_bits{s}", op, a, _divisor(rng, op, s, j)))
    rng = random.Random(0xF0C2)
    for i in range(N_RANDOM):
        ops.append(("random", i % 8, M.rand_operand(rng), M.rand_operand(rng)))
    random.Random(0xF0C3).shuffle(ops)
    return ops


@cocotb.test()
async def test_func(dut):
    """FUNC：≥20,000 次运算，结果与参考模型逐位比较；各类数量打印在日志里。"""
    n_self = M.self_check()
    dut._log.info(f"参考模型自检：{n_self} 例一致")
    ops = func_ops()
    classes = {}
    for cls, op, a, b in ops:
        key = "div_bits" if cls.startswith("div_bits") else cls
        classes[key] = classes.get(key, 0) + 1
    bits_seen = {(op, int(cls[8:])) for cls, op, a, b in ops if cls.startswith("div_bits")}
    assert len(bits_seen) == 4 * 33, "测试台错误：除法被除数有效位 0..32 的类别不全"
    dut._log.info(f"FUNC 运算数：{classes}，合计 {len(ops)}")

    bus = await setup(dut, seed=11)
    rng = random.Random(0xF0C4)
    checked = [0]

    def make_check(want, i, cls, op, a, b):
        def chk(rec, got):
            assert got == want, (f"test_func 第 {i} 次（{cls}）{M.OPS[op]}(OPA={a:#010x}, OPB={b:#010x})："
                                 f"沿 {rec.t} 读 RESULT 得 {got:#018x}，参考模型 {want:#018x}")
            checked[0] += 1
        return chk

    preloaded = False
    for i, (cls, op, a, b) in enumerate(ops):
        bus.ctx = f"test_func 第 {i} 次（{cls}）"
        junk = rng.random() < 0.3
        hi = (rng.getrandbits(32), rng.getrandbits(32), rng.getrandbits(61)) if junk else (0, 0, 0)
        if not preloaded:
            order = "ab" if rng.random() < 0.7 else "ba"
            for w in (((R_OPA, (hi[0] << 32) | a), (R_OPB, (hi[1] << 32) | b)) if order == "ab"
                      else ((R_OPB, (hi[1] << 32) | b), (R_OPA, (hi[0] << 32) | a))):
                await bus.write(*w)
        preloaded = False
        if rng.random() < 0.1:
            await bus.idle(rng.randrange(1, 4))
        t0 = await bus.write(R_CMD, ((hi[2] << 3) | op) & M64)
        assert bus.m.cur.t0 == t0 and bus.m.cur.a == a and bus.m.cur.b == b, "测试台错误：运算没有按计划启动"
        r = rng.random()
        if r < 0.2 and i + 1 < len(ops):
            # 忙时预写下一次的 OPA/OPB（R-10：不影响正在算的运算）
            for _ in range(rng.randrange(0, 5)):
                await bus.read(R_STATUS)
            _, _, na, nb = ops[i + 1]
            await bus.write(R_OPA, (rng.getrandbits(32) << 32) | na)
            await bus.write(R_OPB, (rng.getrandbits(32) << 32) | nb)
            preloaded = True
        elif r < 0.3:
            await bus.idle(rng.randrange(0, 70))
        await bus.poll_done()
        await bus.read(R_RESULT, check=make_check(M.ref(op, a, b), i, cls, op, a, b))
        if rng.random() < 0.1:
            await bus.read(R_CMD)
            await bus.read(R_OPS_DONE)
    await bus.drain()
    assert checked[0] == len(ops), f"核对的运算数 {checked[0]} 不等于计划的 {len(ops)}"
    assert checked[0] >= 20000, f"只核对了 {checked[0]} 次运算，合同要求至少 20,000"
    METRICS["ops_checked"] = checked[0]
    dut._log.info(f"test_func：{checked[0]} 次运算逐位一致，{bus.t} 拍")


# ---------------------------------------------------------------------------
# SPECIAL：手算写死的期望值（不来自参考模型）
# ---------------------------------------------------------------------------

DIV, DIVU, REM, REMU = 4, 5, 6, 7
SPECIAL_CASES = [
    # (说明, op, OPA 写入值(64 位), OPB 写入值(64 位), 手算期望)
    ("DIV 0/0", DIV, 0x00000000, 0x00000000, 0xFFFFFFFF),
    ("DIV 1/0", DIV, 0x00000001, 0x00000000, 0xFFFFFFFF),
    ("DIV -1/0", DIV, 0xFFFFFFFF, 0x00000000, 0xFFFFFFFF),
    ("DIV max/0", DIV, 0x7FFFFFFF, 0x00000000, 0xFFFFFFFF),
    ("DIV min/0", DIV, 0x80000000, 0x00000000, 0xFFFFFFFF),
    ("DIV 0x12345678/0", DIV, 0x12345678, 0x00000000, 0xFFFFFFFF),
    ("DIV 0xDEADBEEF/0（OPB 高 32 位非零，低 32 位为 0）", DIV, 0xDEADBEEF, 0xFFFFFFFF00000000, 0xFFFFFFFF),
    ("DIVU 0/0", DIVU, 0x00000000, 0x00000000, 0xFFFFFFFF),
    ("DIVU 1/0", DIVU, 0x00000001, 0x00000000, 0xFFFFFFFF),
    ("DIVU 0xFFFFFFFF/0", DIVU, 0xFFFFFFFF, 0x00000000, 0xFFFFFFFF),
    ("DIVU 0x80000000/0", DIVU, 0x80000000, 0x00000000, 0xFFFFFFFF),
    ("DIVU 0x12345678/0（OPB 高 32 位非零）", DIVU, 0x12345678, 0xABCDEF0100000000, 0xFFFFFFFF),
    ("REM 0/0", REM, 0x00000000, 0x00000000, 0x00000000),
    ("REM 1/0", REM, 0x00000001, 0x00000000, 0x00000001),
    ("REM -1/0", REM, 0xFFFFFFFF, 0x00000000, 0xFFFFFFFF),
    ("REM max/0", REM, 0x7FFFFFFF, 0x00000000, 0x7FFFFFFF),
    ("REM min/0", REM, 0x80000000, 0x00000000, 0x80000000),
    ("REM 0xDEADBEEF/0", REM, 0xDEADBEEF, 0x00000000, 0xDEADBEEF),
    ("REM -7/0（OPA 高 32 位非零）", REM, 0x55555555FFFFFFF9, 0x00000000, 0xFFFFFFF9),
    ("REMU 0/0", REMU, 0x00000000, 0x00000000, 0x00000000),
    ("REMU 1/0", REMU, 0x00000001, 0x00000000, 0x00000001),
    ("REMU 0xFFFFFFFF/0", REMU, 0xFFFFFFFF, 0x00000000, 0xFFFFFFFF),
    ("REMU 0x80000000/0", REMU, 0x80000000, 0x00000000, 0x80000000),
    ("REMU 0x12345678/0（OPB 高 32 位非零）", REMU, 0x12345678, 0x0000000100000000, 0x12345678),
    ("DIV 溢出 -2^31/-1", DIV, 0x80000000, 0xFFFFFFFF, 0x80000000),
    ("REM 溢出 -2^31/-1", REM, 0x80000000, 0xFFFFFFFF, 0x00000000),
    ("DIV 溢出（操作数高 32 位非零）", DIV, 0xFFFFFFFF80000000, 0x12345678FFFFFFFF, 0x80000000),
    ("REM 溢出（操作数高 32 位非零）", REM, 0x0000000180000000, 0x80000000FFFFFFFF, 0x00000000),
    ("DIVU 0x80000000/0xFFFFFFFF（无符号不溢出）", DIVU, 0x80000000, 0xFFFFFFFF, 0x00000000),
    ("REMU 0x80000000/0xFFFFFFFF", REMU, 0x80000000, 0xFFFFFFFF, 0x80000000),
    ("DIV 溢出邻近 (-2^31+1)/-1", DIV, 0x80000001, 0xFFFFFFFF, 0x7FFFFFFF),
    ("REM 溢出邻近 (-2^31+1)/-1", REM, 0x80000001, 0xFFFFFFFF, 0x00000000),
    ("DIV -2^31/1", DIV, 0x80000000, 0x00000001, 0x80000000),
    ("REM -2^31/1", REM, 0x80000000, 0x00000001, 0x00000000),
    ("DIV -2^31/-2", DIV, 0x80000000, 0xFFFFFFFE, 0x40000000),
    ("DIV -2^31/-2^31", DIV, 0x80000000, 0x80000000, 0x00000001),
    ("DIV max/-1", DIV, 0x7FFFFFFF, 0xFFFFFFFF, 0x80000001),
    ("DIV -7/2", DIV, 0xFFFFFFF9, 0x00000002, 0xFFFFFFFD),
    ("REM -7/2", REM, 0xFFFFFFF9, 0x00000002, 0xFFFFFFFF),
    ("DIV 7/-2", DIV, 0x00000007, 0xFFFFFFFE, 0xFFFFFFFD),
    ("REM 7/-2", REM, 0x00000007, 0xFFFFFFFE, 0x00000001),
]


@cocotb.test()
async def test_special(dut):
    """SPECIAL：除以 0 与有符号溢出，期望值手算写死。"""
    bus = await setup(dut, seed=21)
    n = 0
    for k, (what, op, a, b, want) in enumerate(SPECIAL_CASES):
        # 先放一个不同的结果，确保 RESULT 被这次运算改写过
        bus.ctx = f"test_special 第 {k} 例前的铺垫运算"
        prev = 0x0000AAAA if want != 0x0000AAAA else 0x00005555
        await bus.start_op(0, prev, 1, expect=prev)               # MUL prev*1 = prev（手算）
        await bus.poll_done()
        bus.ctx = f"test_special 第 {k} 例：{what}"
        await bus.write(R_OPA, a)
        await bus.write(R_OPB, b)
        bus.m.override = want
        await bus.write(R_CMD, op)
        await bus.poll_done()
        await bus.read(R_RESULT, check=expect_eq(want, f"SPECIAL {what}"))
        await bus.drain()
        n += 1
    assert n == len(SPECIAL_CASES)
    dut._log.info(f"test_special：{n} 例与手算值一致")


# ---------------------------------------------------------------------------
# HANDSHAKE
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_handshake(dut):
    """HANDSHAKE：BUSY/DONE 的时序，忙时写 CMD 被拒并计数，忙时改写 OPA/OPB 不影响运算，DONE 保持。"""
    bus = await setup(dut, seed=31)
    SLOW = (DIVU, 0xFFFFFFFF, 0x00000007)          # 被除数 32 个有效位，最慢一类

    # 1) 测出慢运算的延迟（只用来安排下面的忙时写入的时刻）
    bus.ctx = "test_handshake 步骤 1：测慢运算延迟"
    t0 = await bus.start_op(*SLOW)
    L = await bus.poll_done() - 1 - t0
    dut._log.info(f"DIVU 0xFFFFFFFF/7 的延迟 L = {L}")
    assert L >= 1

    # 2) RESULT 放一个不同的值：MUL 3*5 = 15
    bus.ctx = "test_handshake 步骤 2"
    await bus.start_op(0, 3, 5)
    await bus.poll_done()
    await bus.read(R_RESULT, check=expect_eq(15, "MUL 3*5"))
    done0 = await bus.read_value(R_OPS_DONE)
    ref0 = await bus.read_value(R_OPS_REFUSED)

    # 3) 慢运算，忙时写 CMD、改写 OPA/OPB
    bus.ctx = "test_handshake 步骤 3：忙时写 CMD、改写 OPA/OPB"
    t0 = await bus.start_op(*SLOW)
    n_ref = 0
    await bus.write(R_CMD, 0xFFFFFFFFFFFFFFF0)           # 沿 t0+1：必定忙（R-8），opcode 0 被拒
    n_ref += 1
    # ("r", 寄存器, 字面期望或 None 只由模型查) / ("w", 寄存器, 写入值) / ("c", CMD 写入值, None：预期被拒)
    sched = [
        ("r", R_STATUS, 0x1), ("r", R_CMD, DIVU), ("r", R_OPS_REFUSED, (ref0 + 1) & M64),
        ("w", R_OPA, 0x1234567800000064), ("w", R_OPB, 0xFFFFFFFF00000007),
        ("r", R_OPA, 0x64), ("r", R_OPB, 0x7), ("r", R_RESULT, None), ("r", R_STATUS, None),
        ("c", 0x6, None), ("r", R_STATUS, None), ("r", R_CMD, DIVU),
        ("c", 0x1, None), ("c", 0xFFFFFFFFFFFFFFFA, None), ("r", R_STATUS, None), ("r", R_OPS_DONE, None),
        ("w", R_OPA, 0x00000064), ("r", R_RESULT, None), ("r", R_STATUS, None),
    ]
    for kind, x, v in sched:
        if bus.t - t0 > L - 2:               # 只在本运算肯定还忙的拍里安排（按步骤 1 的 L）
            break
        if kind == "r":
            # 字面期望只在读之前的沿肯定还忙时成立：sched 只排在 L-2 拍以内
            await bus.read(x, check=None if v is None else expect_eq(v, f"忙时读 {rname(x)}"))
        elif kind == "w":
            await bus.write(x, v)
        else:
            await bus.write(R_CMD, x, hint="refused")
            n_ref += 1
    await bus.poll_done()
    await bus.read(R_RESULT, check=expect_eq(0x24924924,
                                             "忙时改写 OPA/OPB 后，结果应是启动时锁存的 0xFFFFFFFF/7"))
    await bus.read(R_CMD, check=expect_eq(DIVU, "被拒的 CMD 写不改变 CMD 读出值"))
    await bus.read(R_OPS_REFUSED, check=expect_eq((ref0 + n_ref) & M64, f"OPS_REFUSED 应加 {n_ref}"))
    await bus.read(R_OPS_DONE, check=expect_eq((done0 + 1) & M64, "被拒的 CMD 写不产生运算，OPS_DONE 只加 1"))
    await bus.read(R_OPA, check=expect_eq(0x64, "忙时写入的 OPA 读回新值"))
    await bus.read(R_OPB, check=expect_eq(0x7, "忙时写入的 OPB 读回新值"))
    await bus.drain()

    # 4) DONE 保持到下一次启动被接受：空闲、写 OPA/OPB/只读寄存器/未定义索引都不清 DONE
    bus.ctx = "test_handshake 步骤 4：DONE 保持"
    st2 = expect_eq(0x2, "DONE 应保持（STATUS=0x2）直到下一次启动被接受")
    for gap in (0, 1, 5, 37, 100, 250):
        await bus.idle(gap)
        await bus.read(R_STATUS, check=st2)
    for w in ((R_OPA, 0x64), (R_OPB, 0x7), (R_ID, 0), (R_STATUS, 0x1), (R_RESULT, 0), (R_OPS_DONE, 0),
              (R_OPS_REFUSED, 0), (8, 0x3), (0x3FFFF, 0x1), (0x0000B, 0x6), (0x20003, 0x6)):
        await bus.write(*w)
        await bus.read(R_STATUS, check=st2)
    await bus.read(R_RESULT, check=expect_eq(0x24924924, "DONE 保持期间 RESULT 不变"))
    await bus.drain()

    # 5) 只写 CMD 启动下一次：用忙时写入的 OPA=100、OPB=7，REMU 100 % 7 = 2（手算）
    bus.ctx = "test_handshake 步骤 5：用忙时写入的操作数启动"
    t0 = await bus.write(R_CMD, REMU)
    await bus.read(R_STATUS, check=expect_eq(0x1, "R-8：写 CMD 后下一拍的读应看到 STATUS=0x1"))
    await bus.poll_done()
    await bus.read(R_RESULT, check=expect_eq(2, "REMU(100, 7)，操作数是忙时写入的新值"))
    await bus.drain()

    # 6) 每拍轮流读 STATUS/RESULT/OPS_DONE：BUSY/DONE/RESULT/OPS_DONE 同一沿变化（模型检查一致性）
    for op, a, b in ((3, 0xFFFFFFFF, 0xFFFFFFFF), (DIV, 0x80000000, 3), (0, 0x12345678, 0x9ABCDEF0)):
        bus.ctx = f"test_handshake 步骤 6：{M.OPS[op]} 轮流读 STATUS/RESULT/OPS_DONE"
        t0 = await bus.start_op(op, a, b)
        recs = []
        regs = (R_STATUS, R_RESULT, R_OPS_DONE)
        k = 0
        while True:
            recs.append(await bus.read(regs[k % 3]))
            k += 1
            st = [r for r in recs if r.addr == R_STATUS and r.value is not None]
            if st and st[-1].value == 0x2 and k % 3 == 0:
                break
            assert bus.t - t0 < POLL_LIMIT, f"{bus.ctx}：{POLL_LIMIT} 拍内没有读到 DONE"
        await bus.drain()
        stv = [r.value for r in recs if r.addr == R_STATUS]
        assert stv[0] == 0x1, f"{bus.ctx}：沿 {t0 + 1} 的 STATUS 应为 0x1，得 {stv[0]:#x}"
        assert set(stv) <= {0x1, 0x2}, f"{bus.ctx}：STATUS 出现了 0x1/0x2 以外的值 {sorted(set(stv))}"
        cur = bus.m.cur
        assert cur.hi is not None and cur.hi - cur.lo <= 1, \
            f"{bus.ctx}：完成沿没有被读数确定到 2 拍以内（[{cur.lo}, {cur.hi}]）"
    dut._log.info(f"test_handshake：通过，忙时被拒的 CMD 写 {n_ref} 次")


@cocotb.test()
async def test_handshake__edge(dut):
    """HANDSHAKE（R-9、R-11 的边界）：完成沿上的 CMD 写仍被拒；完成沿之后一拍的 CMD 写被接受。
    同一运算先测一次延迟 L（每拍读 STATUS），再按 L 安排；若同一运算两次延迟不同，这里也会失败。"""
    bus = await setup(dut, seed=41)
    cases = [(DIVU, 0xFFFFFFFF, 7), (0, 0x12345678, 0x9ABCDEF0), (REM, 0x80000000, 3), (DIV, 0x00000005, 0x00000002)]
    for op, a, b in cases:
        name = f"{M.OPS[op]}({a:#010x}, {b:#010x})"
        bus.ctx = f"test_handshake__edge {name}：测延迟"
        t0 = await bus.start_op(op, a, b)
        L = await bus.poll_done() - 1 - t0
        await bus.drain()
        if L < 2:
            dut._log.info(f"{name} 延迟 L={L} < 2，完成沿前一拍无法单独读 STATUS，跳过此例")
            continue
        want = M.ref(op, a, b)
        other = (op + 1) % 8

        # A) 完成沿 tc = t0+L 上写 CMD：沿 tc 之前 BUSY=1，应被拒（R-9）
        bus.ctx = f"test_handshake__edge {name}：完成沿上写 CMD（假定延迟仍为 L={L}）"
        rf0 = await bus.read_value(R_OPS_REFUSED)
        dn0 = await bus.read_value(R_OPS_DONE)
        t0 = await bus.start_op(op, a, b)
        await bus.idle(L - 2)                                     # 沿 t0+1 .. t0+L-2
        await bus.read(R_STATUS, check=expect_eq(0x1, f"沿 t0+L-1 = {t0 + L - 1} 应仍忙"))
        await bus.write(R_CMD, other, hint="refused")             # 沿 t0+L = tc
        await bus.read(R_STATUS, check=expect_eq(0x2, f"沿 t0+L+1 = {t0 + L + 1} 应已完成"))
        await bus.read(R_OPS_REFUSED, check=expect_eq((rf0 + 1) & M64, "完成沿上的 CMD 写应计入 OPS_REFUSED"))
        await bus.read(R_CMD, check=expect_eq(op, "完成沿上被拒的 CMD 写不改变 CMD"))
        await bus.read(R_RESULT, check=expect_eq(want, "完成沿上的 CMD 写不影响结果"))
        await bus.read(R_OPS_DONE, check=expect_eq((dn0 + 1) & M64, "只完成了一次运算"))
        await bus.idle(L + 70)
        await bus.read(R_STATUS, check=expect_eq(0x2, "被拒的 CMD 写不启动运算"))
        await bus.read(R_OPS_DONE, check=expect_eq((dn0 + 1) & M64, "被拒的 CMD 写不启动运算"))
        await bus.drain()

        # B) 完成沿之后一拍 t0+L+1 写 CMD：应被接受，新运算立即开始
        bus.ctx = f"test_handshake__edge {name}：完成沿后一拍写 CMD（假定延迟仍为 L={L}）"
        rf0 = await bus.read_value(R_OPS_REFUSED)
        dn0 = await bus.read_value(R_OPS_DONE)
        t0 = await bus.start_op(op, a, b)
        await bus.idle(L - 1)                                     # 沿 t0+1 .. t0+L-1
        await bus.read(R_STATUS, check=expect_eq(0x1, f"沿 t0+L = {t0 + L} 读到的是沿 t0+L 之前的状态，应仍忙"))
        t1 = await bus.write(R_CMD, other, hint="accepted")       # 沿 t0+L+1
        await bus.read(R_STATUS, check=expect_eq(0x1, f"沿 {t1} 接受的新启动后，下一拍 STATUS 应为 0x1"))
        await bus.read(R_CMD, check=expect_eq(other, "被接受的 CMD 写改变 CMD"))
        await bus.poll_done()
        await bus.read(R_RESULT, check=expect_eq(M.ref(other, a, b), "新运算的结果（同一 OPA/OPB）"))
        await bus.read(R_OPS_DONE, check=expect_eq((dn0 + 2) & M64, "两次运算都完成"))
        await bus.read(R_OPS_REFUSED, check=expect_eq(rf0, "完成后的 CMD 写不应计入 OPS_REFUSED"))
        await bus.drain()

        # C/D) RESULT 与 OPS_DONE 和 STATUS 在同一沿 tc = t0+L 改变（R-11）：
        #      沿 t0+L 的读看到 tc 之前（旧值），沿 t0+L+1 的读看到 tc 之后（新值）
        for reg in (R_RESULT, R_OPS_DONE):
            bus.ctx = f"test_handshake__edge {name}：{rname(reg)} 与 DONE 同沿改变（假定延迟仍为 L={L}）"
            await bus.start_op(0, 3, 5)                           # 先让 RESULT = 15（3*5，手算）
            await bus.poll_done()
            await bus.drain()
            assert want != 15
            dn0 = await bus.read_value(R_OPS_DONE)
            old, new = (15, want) if reg == R_RESULT else (dn0, (dn0 + 1) & M64)
            t0 = await bus.start_op(op, a, b)
            await bus.idle(L - 1)                                 # 沿 t0+1 .. t0+L-1
            await bus.read(reg, check=expect_eq(old, f"沿 t0+L = {t0 + L} 的读看到完成沿之前，{rname(reg)} 应为旧值"))
            await bus.read(reg, check=expect_eq(new, f"沿 t0+L+1 = {t0 + L + 1} 的读看到完成沿之后，"
                                                     f"{rname(reg)} 应已是新值（与 DONE 同沿）"))
            await bus.read(R_STATUS, check=expect_eq(0x2, "此时应已完成"))
            await bus.drain()


# ---------------------------------------------------------------------------
# REGS
# ---------------------------------------------------------------------------

UNDEF = [8, 9, 0xA, 0xB, 0xC, 0xF, 0x10, 0x11, 0x13, 0x100, 0x101, 0x103, 0x1000, 0x10001, 0x10003,
         0x1FF00, 0x1FF03, 0x20000, 0x20001, 0x20003, 0x20006, 0x3FFF8, 0x3FFF9, 0x3FFFB, 0x3FFFF]


@cocotb.test()
async def test_regs(dut):
    """REGS：复位值、ID 常数、OPA/OPB/CMD 读回、计数器按次数加 1、未定义索引读 0、
    只读寄存器与未定义索引的写入无效、运算中复位；R-1 读延迟 1、R-2 无应答时 rdata=0。"""
    bus = await setup(dut, strict=True, seed=51)
    rng = random.Random(0x5E65)
    reset_vals = {R_ID: ID_CONST, R_OPA: 0, R_OPB: 0, R_CMD: 0, R_STATUS: 0, R_RESULT: 0,
                  R_OPS_DONE: 0, R_OPS_REFUSED: 0}

    async def check_reset_values(tag):
        bus.ctx = f"test_regs {tag}"
        for r in range(8):
            await bus.read(r, check=expect_eq(reset_vals[r], f"{tag}：{REG_NAMES[r]} 的复位值"))
        for u in UNDEF:
            await bus.read(u, check=expect_eq(0, f"{tag}：未定义索引读 0"))
        await bus.drain()

    # 1) 复位释放后第一拍起，每拍一个读
    await check_reset_values("复位后")

    # 2) OPA/OPB 读回：[63:32] 写入忽略、读为 0；写后下一拍就读（R-3）
    bus.ctx = "test_regs OPA/OPB 读回"
    for _ in range(40):
        va, vb = rng.getrandbits(64), rng.getrandbits(64)
        await bus.write(R_OPA, va)
        await bus.read(R_OPA, check=expect_eq(va & MASK, "OPA 写后下一拍读回 [31:0]，[63:32] 为 0"))
        await bus.write(R_OPB, vb)
        await bus.read(R_OPB, check=expect_eq(vb & MASK, "OPB 写后下一拍读回"))
        await bus.read(R_OPA, check=expect_eq(va & MASK, "写 OPB 不改变 OPA"))
    for v in (0xFFFFFFFFFFFFFFFF, 0xFFFFFFFF00000000, 0x00000000FFFFFFFF, 0x8000000080000000, 0):
        await bus.write(R_OPA, v)
        await bus.write(R_OPB, v ^ M64)
        await bus.read(R_OPA, check=expect_eq(v & MASK, "OPA 读回"))
        await bus.read(R_OPB, check=expect_eq((v ^ M64) & MASK, "OPB 读回"))
    await bus.drain()

    # 3) 只读寄存器和未定义索引的写入不起作用（不改变任何寄存器、不启动运算）
    bus.ctx = "test_regs 只读/未定义索引的写入"
    await bus.write(R_OPA, 0x0000000011111111)
    await bus.write(R_OPB, 0x0000000022222222)
    for r in (R_ID, R_STATUS, R_RESULT, R_OPS_DONE, R_OPS_REFUSED):
        for v in (M64, 0x5555555555555555, 0x3):
            await bus.write(r, v)
    for u in UNDEF:
        await bus.write(u, M64 if u & 1 else 0x0000000000000006)
    for r, want in ((R_ID, ID_CONST), (R_OPA, 0x11111111), (R_OPB, 0x22222222), (R_CMD, 0), (R_STATUS, 0),
                    (R_RESULT, 0), (R_OPS_DONE, 0), (R_OPS_REFUSED, 0)):
        await bus.read(r, check=expect_eq(want, f"只读寄存器/未定义索引写入后 {REG_NAMES[r]} 不变"))
    for u in UNDEF:
        await bus.read(u, check=expect_eq(0, "写过的未定义索引仍读 0"))
    await bus.drain()
    await bus.idle(80)
    await bus.read(R_STATUS, check=expect_eq(0, "未定义索引的写入不应启动运算"))
    await bus.read(R_OPS_DONE, check=expect_eq(0, "未定义索引的写入不应启动运算"))
    await bus.drain()

    # 4) CMD 读回、OPS_DONE/OPS_REFUSED 按次数加 1
    done = 0
    refused = 0
    for i in range(24):
        op = i % 8 if i < 16 else rng.randrange(8)
        a, b = rng.getrandbits(32), rng.getrandbits(32)
        bus.ctx = f"test_regs 计数第 {i} 次 {M.OPS[op]}"
        hi = rng.getrandbits(61)
        await bus.write(R_OPA, a)
        await bus.write(R_OPB, b)
        await bus.write(R_CMD, ((hi << 3) | op) & M64)
        nrej = i % 4
        if nrej:
            await bus.write(R_CMD, (op + 1) % 8)          # 沿 t0+1：必定忙（R-8），模型确定被拒
            refused += 1
        await bus.read(R_CMD, check=expect_eq(op, "CMD 读出最后被接受的操作码 [2:0]，其余位 0"))
        if op in M.DIV_OPS and M.dividend_bits(op, a) >= 24:
            for j in range(nrej - 1):                      # 被除数 ≥24 位的除法：之后几拍仍忙
                await bus.write(R_CMD, (op + 2 + j) % 8, hint="refused")
                refused += 1
        await bus.read(R_STATUS)
        await bus.poll_done()
        done += 1
        await bus.read(R_OPS_DONE, check=expect_eq(done, f"OPS_DONE 应为 {done}"))
        await bus.read(R_OPS_REFUSED, check=expect_eq(refused, f"OPS_REFUSED 应为 {refused}"))
        await bus.read(R_CMD, check=expect_eq(op, "被拒的 CMD 写不改变 CMD"))
        await bus.read(R_RESULT, check=expect_eq(M.ref(op, a, b), "结果"))
        await bus.drain()

    # 5) 运算进行中复位：复位沿上的读写被丢弃；复位后各寄存器回到复位值，被放弃的运算不再完成
    for k, accs in enumerate((
            [("w", R_OPA, 0x99), ("r", R_STATUS), ("w", R_CMD, 0x5), ("r", R_ID)],
            [("r", R_OPS_DONE), ("w", R_OPB, 0x77), None, ("w", R_OPA, 0x1234)],
            [None, None, ("w", R_CMD, 0x7)])):
        bus.ctx = f"test_regs 运算中复位 {k}"
        await bus.write(R_OPA, 0x7FFFFFFF)
        await bus.write(R_OPB, 0x3)
        await bus.write(R_CMD, 0x0)                 # 先完成一次，让 RESULT/OPS_DONE/CMD 非零
        await bus.poll_done()
        await bus.write(R_CMD, 0x5)                 # 上一运算已完成：被接受，DIVU 0x7FFFFFFF/3 开始
        await bus.write(R_CMD, 0x6)                 # 沿 t0+1 必定忙：被拒，OPS_REFUSED 非零
        await bus.idle(1 + k)
        await bus.reset(len(accs), accesses=accs)
        await check_reset_values(f"运算中复位 {k} 后")
        await bus.idle(120)
        bus.ctx = f"test_regs 运算中复位 {k} 后等待"
        await bus.read(R_STATUS, check=expect_eq(0, "复位放弃的运算不应再完成"))
        await bus.read(R_OPS_DONE, check=expect_eq(0, "复位放弃的运算不应计入 OPS_DONE"))
        await bus.read(R_RESULT, check=expect_eq(0, "复位放弃的运算不应写 RESULT"))
        await bus.drain()
        # 复位后照常工作
        await bus.write(R_OPA, 0x100)
        await bus.write(R_OPB, 0x10)
        await bus.write(R_CMD, 0x5)
        await bus.poll_done()
        await bus.read(R_RESULT, check=expect_eq(0x10, "复位后 DIVU 0x100/0x10"))
        await bus.read(R_OPS_DONE, check=expect_eq(1, "复位后第一次运算 OPS_DONE=1"))
        await bus.drain()

    # 6) 复位时 DONE=1（空闲）：STATUS 回到 0
    bus.ctx = "test_regs 空闲时复位"
    await bus.idle(3)
    await bus.reset(2)
    await check_reset_values("空闲时复位后")

    # 7) 每拍一个读，全部 8 个寄存器轮流 200 拍
    bus.ctx = "test_regs 每拍连续读"
    for i in range(200):
        await bus.read(i % 8)
    await bus.drain()

    # R-1：每个读恰好在下一拍应答
    bad = sorted(set(bus.lat) - {1})
    assert not bad, f"R-1：读延迟应恒为 1 拍（沿 t 采到读，沿 t+1 采到 rvalid），实测出现 {bad}"
    assert bus.answered >= 500, f"测试台错误：只完成了 {bus.answered} 次读"
    dut._log.info(f"test_regs：{bus.answered} 次读全部 1 拍应答，复位丢弃 {bus.dropped} 个在途读")


# ---------------------------------------------------------------------------
# LATENCY
# ---------------------------------------------------------------------------

def latency_ops():
    rng = random.Random(0x1A7E)
    ops = []
    for op in range(4):
        for a, b in ((0xFFFFFFFF, 0xFFFFFFFF), (0x80000000, 0x80000000), (0, 0), (1, 1)):
            ops.append((f"mul", op, a, b))
        for _ in range(25):
            ops.append(("mul", op, M.rand_operand(rng), M.rand_operand(rng)))
    named = [(DIV, 0x80000000, 3), (DIVU, 0xFFFFFFFF, 7), (REM, 0x80000000, 3), (REMU, 0xFFFFFFFF, 7),
             (DIV, 0x80000000, 1), (DIVU, 0xFFFFFFFF, 1), (REM, 0x80000000, 1), (REMU, 0xFFFFFFFF, 1),
             (DIV, 0x80000000, 0xFFFFFFFF), (REM, 0x80000000, 0xFFFFFFFF),
             (DIVU, 0xFFFFFFFF, 0xFFFFFFFF), (REMU, 0xFFFFFFFF, 0xFFFFFFFF),
             (DIV, 0x80000000, 0), (DIVU, 0xFFFFFFFF, 0), (REM, 0x80000000, 0), (REMU, 0xFFFFFFFF, 0),
             (DIV, 0x80000000, 0x7FFFFFFF), (DIVU, 0xFFFFFFFF, 0x80000000)]
    for op, a, b in named:
        ops.append(("div_named", op, a, b))
    for op in M.DIV_OPS:
        for s in range(33):
            for j in range(7):
                a = (M.signed_with_magnitude_bits(rng, s) if op in M.SIGNED_DIV_OPS
                     else M.value_with_bits(rng, s))
                b = [1, 3, 7, 0, MASK, rng.getrandbits(32),
                     M.value_with_bits(rng, max(1, min(31, s)))][j]
                ops.append(("div_bits", op, a, b))
    for i in range(400):
        ops.append(("random", i % 8, rng.getrandbits(32), M.rand_operand(rng)))
    return ops


@cocotb.test()
async def test_latency(dut):
    """LATENCY：每次运算从 CMD 写被采样的沿 t0 到 STATUS 变 DONE=1 的沿 tc，L = tc − t0 ≤ 64。
    从 t0+1 起每拍读 STATUS，第一次读到 DONE=1 的读在沿 tr 被采样，tc = tr − 1（R-13）。"""
    bus = await setup(dut, seed=61)
    ops = latency_ops()
    worst = {}
    per_op = {}
    overall = (-1, None)
    for i, (cls, op, a, b) in enumerate(ops):
        bus.ctx = f"test_latency 第 {i} 次（{cls}）"
        t0 = await bus.start_op(op, a, b)
        tr = await bus.poll_done()
        L = tr - 1 - t0
        assert L >= 1
        s = M.dividend_bits(op, a) if op in M.DIV_OPS else -1
        key = (op, s)
        worst[key] = max(worst.get(key, -1), L)
        per_op[op] = max(per_op.get(op, -1), L)
        if L > overall[0]:
            overall = (L, (op, a, b))
        await bus.read(R_RESULT)                      # 模型核对结果
    await bus.drain()
    for op in M.DIV_OPS:
        assert (op, 32) in worst, f"测试台错误：{M.OPS[op]} 没有覆盖被除数 32 个有效位"
    summary = ", ".join(f"{M.OPS[o]} {per_op[o]}" for o in range(8))
    divs = "; ".join(f"{M.OPS[o]}: " + " ".join(f"{s}:{worst[(o, s)]}" for s in range(33)) for o in M.DIV_OPS)
    dut._log.info(f"各指令最坏延迟：{summary}")
    dut._log.info(f"除法按被除数有效位 s 的最坏延迟（s:L）：{divs}")
    L, (op, a, b) = overall
    METRICS["max_latency_cycles"] = L
    assert L <= 64, (f"LATENCY：最坏延迟 {L} 拍超过 64（{M.OPS[op]}(OPA={a:#010x}, OPB={b:#010x})）；"
                     f"各指令最坏：{summary}")
    dut._log.info(f"test_latency：{len(ops)} 次运算，最坏 {L} 拍（{M.OPS[op]}({a:#010x}, {b:#010x})）")
