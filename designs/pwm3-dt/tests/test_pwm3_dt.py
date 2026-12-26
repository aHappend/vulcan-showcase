"""顶层 pwm3_dt 的测试：REGS、FUNC_STATS。只经 softreg 寄存器总线。

每拍在下降沿驱动下一个上升沿要采样的总线信号，并读 reg_rvalid/reg_rdata（第 t 拍的值）。
参考模型 pwm3_model.Top 逐沿推进；每次读的应答时刻（普通读第 t 拍，WAIT 第 t+959 拍）和数据都与模型比对，
任何多余的 reg_rvalid 都判失败；每次读都必须在 1023 拍内应答。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

import pwm3_model as M
from pwm3_model import Top

METRICS = {}
ALL1 = (1 << 64) - 1
NAMES = {M.ID: "ID", M.CTRL: "CTRL", M.PERIOD: "PERIOD", M.CMP0: "CMP0", M.CMP1: "CMP1", M.CMP2: "CMP2",
         M.DEAD: "DEAD", M.CLEAR: "CLEAR", M.STATUS: "STATUS", M.PERIODS: "PERIODS", M.ACT_PD: "ACT_PD",
         M.ACT_CMP: "ACT_CMP"}
for _k in range(3):
    NAMES[M.HCNT0 + _k] = f"HCNT{_k}"
    NAMES[M.LCNT0 + _k] = f"LCNT{_k}"
    NAMES[M.MINGAP0 + _k] = f"MINGAP{_k}"
    NAMES[M.OVERLAP0 + _k] = f"OVERLAP{_k}"
STATS = [M.HCNT0 + k for k in range(6)] + [M.MINGAP0 + k for k in range(3)] + [M.OVERLAP0 + k for k in range(3)]


def nm(a):
    if M.is_wait(a):
        return f"WAIT[{a - M.WAIT0}]"
    return NAMES.get(a, f"未映射 {a:#07x}")


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.m = Top()
        self.t = -1                  # 当前拍号（已过的上升沿数 - 1）
        self.sched = {}              # 应答拍 -> (期望值, 地址, 采样沿)
        self.wait_until = -1         # WAIT 挂起到哪一拍应答
        self.cur = {}
        self.rst = 1
        self.reads = 0
        self.tag = ""
        self.last = None             # 最近一次读到的值
        self.wait_lat = []
        for k, v in (("rst_n", 0), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
            self._w(k, v)

    def _w(self, k, v):
        if self.cur.get(k) != v:
            getattr(self.dut, k).value = v
            self.cur[k] = v

    async def tick(self, read=None, write=None, rst=False):
        self._w("rst_n", 0 if rst else 1)
        self._w("reg_read", 1 if read is not None else 0)
        self._w("reg_write", 1 if write is not None else 0)
        if read is not None:
            self._w("reg_addr", read)
        elif write is not None:
            self._w("reg_addr", write[0])
        if write is not None:
            self._w("reg_wdata", write[1])
        await FallingEdge(self.dut.clk)
        self.t += 1
        t = self.t
        if rst:
            self.m.edge(rst=True)
            self.sched.clear()
            self.wait_until = -1
        else:
            if read is not None:
                if t <= self.wait_until:
                    pass                                    # 挂起期间的读被忽略（spec 第 4 节）
                elif M.is_wait(read):
                    self.sched[t + M.WAIT_LATENCY - 1] = (read, read, t)
                    self.wait_until = t + M.WAIT_LATENCY - 1
                else:
                    self.sched[t] = (self.m.read_value(read), read, t)
            self.m.edge(write=write)
        rv = int(self.dut.reg_rvalid.value)
        exp = self.sched.pop(t, None)
        if exp is None:
            assert rv == 0, (f"[{self.tag}] 第 {t} 拍 reg_rvalid=1，但此拍没有应答的读（多余或重复的应答；"
                             f"reg_rdata={int(self.dut.reg_rdata.value):#x}）")
            return None
        val, addr, t0 = exp
        assert rv == 1, (f"[{self.tag}] 读 {nm(addr)}（索引 {addr:#07x}）在沿 {t0} 被采样，第 {t} 拍应 reg_rvalid=1"
                         f"（读延迟 {t - t0 + 1} 拍），实际为 0")
        got = int(self.dut.reg_rdata.value)
        assert got == val, (f"[{self.tag}] 第 {t} 拍 读 {nm(addr)}（索引 {addr:#07x}，沿 {t0} 采样）= {got:#x}，"
                            f"参考模型期望 {val:#x}。模型：CTRL={self.m.ctrl} P={self.m.period} C={self.m.cmp} "
                            f"D={self.m.dead} 生效 aP={self.m.core.aP} aC={self.m.core.aC} aD={self.m.core.aD} "
                            f"K={self.m.core.K} hold={self.m.core.hold}")
        self.reads += 1
        self.last = got
        if M.is_wait(addr):
            self.wait_lat.append(t - t0 + 1)
        return got

    async def idle(self, k):
        for _ in range(k):
            await self.tick()

    async def write(self, a, d, gap=0):
        await self.tick(write=(a, d))
        await self.idle(gap)

    async def read(self, a, gap=0):
        """读一次，直到应答（普通读当拍，WAIT 960 拍），返回读到的值（已与模型比对）。"""
        v = await self.tick(read=a)
        n = 0
        while v is None and self.sched:
            v = await self.tick()
            n += 1
            assert n < 1023, f"[{self.tag}] 读 {nm(a)} 1023 拍内没有应答"
        assert v is not None, f"[{self.tag}] 读 {nm(a)} 没有应答"
        await self.idle(gap)
        return v

    async def reset(self, k=3):
        for _ in range(k):
            await self.tick(rst=True)

    async def config(self, P, C, D, ctrl=None, gap=0):
        await self.write(M.PERIOD, P, gap)
        for i in range(3):
            await self.write(M.CMP0 + i, C[i], gap)
        await self.write(M.DEAD, D, gap)
        if ctrl is not None:
            await self.write(M.CTRL, ctrl, gap)


async def start(dut):
    b = Bus(dut)
    Clock(dut.clk, 10, unit="ns").start(start_high=False)
    await b.reset()
    return b


# ====================================================================== REGS
@cocotb.test()
async def test_regs(dut):
    b = await start(dut)
    b.tag = "REGS 复位值"
    for a, want in M.RESET_VALUES.items():
        v = await b.read(a)
        assert v == want, f"复位后 {nm(a)} = {v:#x}，寄存器表的复位值 {want:#x}"
    unmapped = [0x01, 0x02, 0x10, 0x15, 0x1F, 0x27, 0x2F, 0x36, 0x37, 0x3B, 0x3F, 0x44, 0x1FFF, 0x2200, 0x1FF00,
                0x1FFFF, 0x3FFFF, 0x30000]
    aliases = [0x20 | (1 << k) for k in range(6, 18) if k != 13]          # CTRL 的高位别名（0x2020 是 WAIT）
    aliases += [0x21 | (1 << 17), 0x25 | (1 << 16), 0x00 | (1 << 17), 0x40 | (1 << 15), 0x30 | (1 << 12)]
    b.tag = "REGS 未映射索引"
    for a in unmapped + aliases:
        v = await b.read(a)
        assert v == 0, f"未映射索引 {a:#07x} 读到 {v:#x}，期望 0（全部 18 位地址都要译码）"
    b.tag = "REGS 读写、高位忽略"
    await b.write(M.CTRL, 0xFFFF_FFFF_FFFF_FFFC)
    assert await b.read(M.CTRL) == 0, "CTRL 写 0x...FFFC 后应读 0（只有 bit0、bit1）"
    await b.write(M.PERIOD, 0xDEAD_BEEF_0000_1234)
    await b.write(M.CMP0, 0xFFFF_0000_0000_ABCD)
    await b.write(M.CMP1, 0x1_0001)
    await b.write(M.CMP2, ALL1)
    await b.write(M.DEAD, 0x1A5)
    for a, w in ((M.PERIOD, 0x1234), (M.CMP0, 0xABCD), (M.CMP1, 0x0001), (M.CMP2, 0xFFFF), (M.DEAD, 0xA5)):
        v = await b.read(a)
        assert v == w, f"{nm(a)} 回读 {v:#x}，期望 {w:#x}（只用写数据的低位）"
    b.tag = "REGS 只读/未映射写忽略"
    for a in [M.ID, M.HCNT0, M.LCNT0 + 2, M.MINGAP0, M.OVERLAP0 + 1, M.STATUS, M.PERIODS, M.ACT_PD, M.ACT_CMP,
              M.WAIT0, M.WAIT0 + 7, 0x01, 0x15] + aliases + [0x1FF05, 0x3FFFF]:
        await b.write(a, ALL1)
    for a, w in ((M.ID, M.ID_VALUE), (M.CTRL, 0), (M.PERIOD, 0x1234), (M.DEAD, 0xA5), (M.MINGAP0, 0xFFFF),
                 (M.OVERLAP0 + 1, 0), (M.STATUS, 0), (M.PERIODS, 0), (M.ACT_PD, 0), (M.ACT_CMP, 0), (M.HCNT0, 0)):
        v = await b.read(a)
        assert v == w, f"写只读或未映射索引之后 {nm(a)} = {v:#x}，期望不变 {w:#x}"
    # ---- EN：写 CTRL=1 在沿 E0 采样，u_pwm 在 E0+1 启动；STATUS 读的是第 t-1 拍
    b.tag = "REGS 使能"
    await b.config(10, (5, 0, 10), 2)
    await b.write(M.CTRL, 1)
    E0 = b.t
    s1 = await b.read(M.STATUS)          # 沿 E0+1 采样：第 E0 拍，尚未运行
    s2 = await b.read(M.STATUS)          # 沿 E0+2 采样：第 E0+1 拍，启动边界
    assert b.t == E0 + 2
    assert s1 & 1 == 0 and s2 & 1 == 1, f"写 EN 后 STATUS.run：第 E0 拍 {s1 & 1}、第 E0+1 拍 {s2 & 1}，期望 0、1"
    assert await b.read(M.CTRL) == 1
    seen_h = seen_l = 0
    for _ in range(60):
        s = await b.read(M.STATUS)
        seen_h |= (s >> 8) & 7
        seen_l |= (s >> 12) & 7
    assert seen_h == 0b101 and seen_l == 0b011, f"运行中 STATUS 输出位 pwm_h 出现过 {seen_h:03b}、pwm_l {seen_l:03b}，期望 101、011"
    v = await b.read(M.ACT_PD)
    assert v == 10 | (2 << 16), f"启动后 ACT_PD={v:#x}，期望 {10 | (2 << 16):#x}"
    v = await b.read(M.ACT_CMP)
    assert v == 5 | (10 << 32), f"启动后 ACT_CMP={v:#x}，期望 {5 | (10 << 32):#x}"
    p0 = await b.read(M.PERIODS)
    await b.idle(200)
    p1 = await b.read(M.PERIODS)
    assert p1 - p0 in (10, 11), f"两次读相隔 201 拍（P=10，周期 20 拍），PERIODS 增加 {p1 - p0}，期望 10 或 11"
    # ---- ESTOP：写 CTRL=3 在沿 E0 采样，第 E0+1 拍起全 0；STATUS.hold
    b.tag = "REGS 急停"
    for _ in range(200):
        s = await b.read(M.STATUS)
        if (s >> 8) & 1:                  # 第 0 对高边正开着（再过 1 拍仍开着）
            break
    await b.write(M.CTRL, 3)
    sa = await b.read(M.STATUS)           # 第 E0 拍：仍是定义值
    sb = await b.read(M.STATUS)           # 第 E0+1 拍：全 0，hold
    assert (sb >> 8) & 0x77 == 0 and sb & 3 == 3, f"写 ESTOP 后下一拍 STATUS={sb:#x}，期望输出位全 0、run=1、hold=1"
    assert sa & 2 == 0, f"写 ESTOP 的那一拍 STATUS={sa:#x}，hold 应还是 0"
    await b.idle(45)
    for a in (M.HCNT0, M.HCNT0 + 2, M.LCNT0, M.LCNT0 + 1):
        v = await b.read(a)
        assert v == 0, f"急停期间的完整周期之后 {nm(a)}={v}，期望 0"
    await b.write(M.CTRL, 1)
    await b.idle(30)
    s = await b.read(M.STATUS)
    assert s & 2 == 0, f"清除急停并过了边界后 STATUS.hold 仍为 1（{s:#x}）"
    # ---- CLEAR bit0：立即清零 MINGAP/OVERLAP
    b.tag = "REGS CLEAR bit0"
    await b.config(20, (10, 12, 8), 3)
    await b.idle(50)                       # 新配置已生效
    await b.write(M.CLEAR, 1)
    await b.idle(150)
    v = await b.read(M.MINGAP0)
    assert v == 3, f"P=20 C=10 D=3 运行后 MINGAP0={v}，期望 3"
    await b.write(M.DEAD, 6)
    await b.idle(100)
    assert await b.read(M.MINGAP0) == 3, "D 变大后 MINGAP0 仍应是最小值 3"
    await b.write(M.CLEAR, 1)
    v0 = await b.read(M.MINGAP0)           # 精确值由模型逐次比对；这里再要求至少一对读到清零后的 0xFFFF
    v1 = await b.read(M.MINGAP0 + 1)
    assert 0xFFFF in (v0, v1), f"CLEAR bit0 之后紧接着读 MINGAP0={v0:#x} MINGAP1={v1:#x}，期望已清为 0xFFFF"
    await b.idle(100)
    v = await b.read(M.MINGAP0)
    assert v == 6, f"CLEAR 之后 D=6 的间隔记录后 MINGAP0={v}，期望 6"
    # ---- CLEAR bit1：预约到下一个边界
    b.tag = "REGS CLEAR bit1"
    await b.write(M.DEAD, 2)
    await b.idle(60)                       # D=2 已生效并有间隔
    for _ in range(40):                    # 找一个离边界较远的时刻写预约
        if 5 <= b.m.core.K <= 20:
            break
        await b.idle(1)
    await b.write(M.CLEAR, 2)
    c1 = await b.read(M.CLEAR)
    st = await b.read(M.STATUS)
    mg = await b.read(M.MINGAP0)
    assert c1 == 2 and (st >> 2) & 1, f"写 CLEAR=0b10 后 CLEAR 读 {c1:#x}、STATUS.bit2={(st >> 2) & 1}，期望 2、1（预约未执行）"
    assert mg == 2, f"预约清零执行前 MINGAP0={mg}，期望仍为 2"
    await b.idle(45)
    c2 = await b.read(M.CLEAR)
    assert c2 == 0, f"过了边界后 CLEAR 读 {c2:#x}，预约应已执行"
    await b.write(M.CLEAR, 3)
    assert await b.read(M.CLEAR) == 2, "CLEAR=0b11：立即清零之后预约仍挂着"
    await b.idle(45)
    # ---- WAIT：正好 960 拍应答、返回索引；挂起中写照常处理、读被忽略
    b.tag = "REGS WAIT"
    for j in (0, 1, 0x155, 511):
        t0 = b.t + 1
        v = await b.read(M.WAIT0 + j)
        assert v == M.WAIT0 + j and b.t - t0 + 1 == M.WAIT_LATENCY, (
            f"WAIT[{j}] 读延迟 {b.t - t0 + 1} 拍、值 {v:#x}，期望 {M.WAIT_LATENCY} 拍、{M.WAIT0 + j:#x}")
    await b.tick(read=M.WAIT0 + 300)
    await b.idle(100)
    await b.tick(write=(M.CMP0, 0x77))     # 挂起中的写照常处理
    await b.idle(100)
    await b.tick(read=M.ID)                # 挂起中的读被忽略：此拍不得应答
    while b.sched:
        await b.tick()
    assert await b.read(M.CMP0) == 0x77, "WAIT 挂起期间写的 CMP0 没有生效"
    # ---- 第二次复位：活动之后寄存器回到复位值
    b.tag = "REGS 第二次复位"
    await b.write(M.CTRL, 3)
    await b.reset(2)
    for a, want in M.RESET_VALUES.items():
        v = await b.read(a)
        assert v == want, f"运行后再复位，{nm(a)} = {v:#x}，复位值 {want:#x}"
    METRICS["wait_latency_cycles"] = max(b.wait_lat)
    assert set(b.wait_lat) == {M.WAIT_LATENCY}, f"WAIT 读延迟 {sorted(set(b.wait_lat))}"


# ====================================================================== FUNC_STATS
@cocotb.test()
async def test_func_stats(dut):
    b = await start(dut)
    rng = random.Random(99)
    cov = {"HCNT 非 0": 0, "LCNT 非 0": 0, "MINGAP<0xFFFF": 0, "急停中快照 0": 0, "MINGAP>255": 0, "MINGAP=0xFFFE": 0}
    mg_vals = set()

    async def read_stats(tag):
        b.tag = tag
        for a in STATS + [M.STATUS, M.PERIODS, M.ACT_PD, M.ACT_CMP, M.CLEAR]:
            v = await b.read(a, rng.choice([0, 0, 1, 5]))
            if M.HCNT0 <= a < M.HCNT0 + 3 and v:
                cov["HCNT 非 0"] += 1
            if M.LCNT0 <= a < M.LCNT0 + 3 and v:
                cov["LCNT 非 0"] += 1
            if M.HCNT0 <= a < M.HCNT0 + 6 and v == 0 and b.m.ctrl == 3 and b.m.core.hold:
                cov["急停中快照 0"] += 1
            if M.MINGAP0 <= a < M.MINGAP0 + 3:
                if v < 0xFFFF:
                    cov["MINGAP<0xFFFF"] += 1
                    mg_vals.add(v)
                if 255 < v < 0xFFFE:
                    cov["MINGAP>255"] += 1
                if v == 0xFFFE:
                    cov["MINGAP=0xFFFE"] += 1
            if M.OVERLAP0 <= a < M.OVERLAP0 + 3:
                assert v == 0, f"{nm(a)} = {v}，同时为 1 的拍数应为 0"

    def rcfg():
        P = rng.choice([0, 1, 2, rng.randint(3, 40), rng.randint(3, 200), rng.randint(200, 1500)])
        Pe = P or 1
        D = rng.choice([0, 1, 254, 255, rng.randint(0, 30), rng.randint(0, 255)])
        C = tuple(rng.choice([0, Pe - 1, P, P + 1, rng.randint(1, Pe), D // 2, D // 2 + 1, max(0, Pe - D // 2)])
                  for _ in range(3))
        return P, C, D

    # 定向：两边都被丢弃的一段让间隔 > 255（审查 3-plan），以及 > 65534 时饱和于 0xFFFE
    b.tag = "FUNC_STATS 长间隔"
    await b.config(50, (50, 50, 50), 5, ctrl=1)
    await b.idle(300)
    await b.config(50, (25, 25, 25), 255)
    await b.write(M.CLEAR, 1)
    await b.idle(900)
    await b.config(50, (0, 0, 0), 5)
    await b.idle(300)
    await read_stats("FUNC_STATS 长间隔 900")
    await b.config(50, (50, 50, 50), 5)
    await b.idle(300)
    await b.config(50, (25, 25, 25), 255)
    await b.write(M.CLEAR, 1)
    await b.idle(70000)
    await b.config(50, (0, 0, 0), 5)
    await b.idle(300)
    await read_stats("FUNC_STATS 饱和 0xFFFE")
    # 随机序列
    await b.config(*rcfg(), ctrl=1)
    for seg in range(70):
        u = rng.random()
        gap = rng.choice([0, 0, 1, 3, rng.randint(0, 200)])
        if u < 0.40:
            P, C, D = rcfg()
            await b.config(P, C, D, gap=gap)
            if rng.random() < 0.5:
                await b.write(M.CLEAR, rng.choice([1, 2, 3]))
        elif u < 0.55:
            await b.write(M.CTRL, 3)
            await b.idle(rng.randint(1, 3000))
            await read_stats(f"FUNC_STATS 段 {seg} 急停中")
            await b.write(M.CTRL, 1)
        elif u < 0.65:
            await b.write(M.CTRL, 0)
            await b.idle(rng.randint(0, 50))
            await b.write(M.CLEAR, rng.choice([1, 2]))
            await b.write(M.CTRL, rng.choice([1, 1, 3]))
        elif u < 0.75:
            await b.write(M.CLEAR, rng.choice([1, 2, 3]))
        else:
            # 一个周期内多次改写
            for _ in range(rng.randint(2, 5)):
                await b.write(rng.choice([M.PERIOD, M.CMP0, M.CMP1, M.CMP2, M.DEAD]), rng.randint(0, 300),
                              rng.randint(0, 30))
        await b.idle(rng.randint(10, 4000))
        if rng.random() < 0.3:
            b.tag = f"FUNC_STATS 段 {seg} STATUS 逐拍"
            for _ in range(rng.randint(20, 200)):
                await b.read(M.STATUS)
        await read_stats(f"FUNC_STATS 段 {seg}")
        if b.m.ctrl & 1 == 0:
            await b.write(M.CTRL, 1)
    for k, v in cov.items():
        assert v > 0, f"FUNC_STATS：覆盖项“{k}”没有出现（{cov}）"
    assert len(mg_vals) >= 8, f"FUNC_STATS：MINGAP 只读到 {sorted(mg_vals)} 几种值"
    assert cov["HCNT 非 0"] >= 30 and cov["LCNT 非 0"] >= 30, f"FUNC_STATS：非 0 快照太少 {cov}"
    METRICS["func_stats_reads"] = b.reads
