"""rvc_expand（softreg role）的 cocotb 测试：只经端口驱动。

需求：FUNC（test_func）、REGMAP（test_regmap、test_regmap__random、test_regmap__count）。
主参考模型：tests/rvc_ref.py（Verifier 按规范 20191213 第 16 章独立编写），先在 spec/anchors.json 的 64 个锚点上自检。
总线时序（spec/architecture.md §2–§4）：沿 k 采样读写；读在沿 k 之后那一拍给出恰好一拍 reg_rvalid（延迟 1）；
同沿读写：写生效，读返回旧状态；rvalid 为低（含 rst_n 为低）的周期 reg_rdata = 0。

驱动方式：每个下降沿先采样输出（反映上一个上升沿），再驱动下一个上升沿的输入；参考的寄存器模型在驱动时
就按“该沿读取旧值、再写入”计算期望。每个 reg_rvalid 配最早未应答的读；没有未应答的读时出现 rvalid 判多余脉冲；
一个读超过 1023 拍未应答判超时。所有检查在第一处不符时立刻失败。每拍工作量与输出值无关。
"""
import collections
import json
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

import rvc_ref

TOP = "rvc_expand"
READS = ["spec/anchors.json"]
METRICS = {}

ID_VALUE = 0x5256434558500001
RESULT_RESET = 0x0000000100000000
MASK64 = (1 << 64) - 1
TIMEOUT_CYCLES = 1023
A_ID, A_INSN, A_RESULT, A_WRCNT = 0, 1, 2, 3
# 18 位地址中“其余地址”的代表：低位与 0..3 相同的高位别名、边界、全 1
OTHER_ADDRS = [4, 5, 6, 7, 8, 0xF, 0x10, 0x11, 0x100, 0x1000, 0x8000, 0x10000, 0x10001, 0x10002, 0x10003,
               0x20000, 0x20001, 0x20002, 0x20003, 0x30001, 0x3FFFC, 0x3FFFD, 0x3FFFE, 0x3FFFF, 0x2AAAA, 0x15555,
               0x00004 | 0x40, 0x0FFFF]


def _anchors():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "spec", "anchors.json")) as f:
        return json.load(f)["anchors"]


def fmt_result(v):
    return (f"{v:#018x} (insn32={v & 0xFFFFFFFF:#010x} illegal={(v >> 32) & 1} "
            f"[47:33]={(v >> 33) & 0x7FFF:#x} echo={(v >> 48) & 0xFFFF:#06x})")


class Bus:
    """逐沿驱动寄存器总线，并用寄存器模型检查每个读。"""

    def __init__(self, dut, check_idle_rdata=False):
        self.dut = dut
        self.check_idle = check_idle_rdata
        self.edge = 1                 # 下一个将被驱动的上升沿序号（沿 0 是 start() 时 rst_n=0 的第一个沿）
        self.insn = 0
        self.wrcnt = 0
        self.pending = collections.deque()   # (沿序号, 地址, 期望, 额外期望, 说明)
        self.latencies = collections.Counter()
        self.answered = 0
        self.dropped = 0

    # ---- 寄存器模型 ----
    def value(self, addr):
        if addr == A_ID:
            return ID_VALUE
        if addr == A_INSN:
            return self.insn
        if addr == A_RESULT:
            return rvc_ref.result(self.insn)
        if addr == A_WRCNT:
            return self.wrcnt
        return 0

    def reset_model(self):
        self.insn = 0
        self.wrcnt = 0

    # ---- 一个周期 ----
    async def step(self, read=None, write=None, rst=False, want=None, what=""):
        """read: 读的地址；write: (地址, 64 位数据)；同时给出时地址必须相同（总线只有一个 reg_addr）。
        want: 除模型外另需相等的字面期望（锚点、复位值）；what: 失败消息里的说明。"""
        dut = self.dut
        await FallingEdge(dut.clk)
        self._sample()
        if read is not None and write is not None:
            assert read == write[0], "测试自身错误：同拍读写必须同一地址"
        addr = read if read is not None else (write[0] if write is not None else 0)
        dut.rst_n.value = 0 if rst else 1
        dut.reg_read.value = 1 if read is not None else 0
        dut.reg_write.value = 1 if write is not None else 0
        dut.reg_addr.value = addr
        dut.reg_wdata.value = write[1] if write is not None else 0
        e = self.edge
        self.edge += 1
        # 模型应用沿 e
        if rst:
            self.dropped += len(self.pending)
            self.pending.clear()
            self.reset_model()
            return
        if read is not None:
            self.pending.append((e, read, self.value(read), want, what))
        if write is not None and write[0] == A_INSN:
            self.insn = write[1] & 0xFFFF
            self.wrcnt = (self.wrcnt + 1) & MASK64

    def _sample(self):
        dut = self.dut
        now = self.edge - 1           # 输出反映的是沿 now 之后的状态
        rv = dut.reg_rvalid.value
        rd = dut.reg_rdata.value
        assert rv.is_resolvable and rd.is_resolvable, (
            f"沿 {now} 之后：reg_rvalid={rv} reg_rdata={rd} 含 X/Z")
        rv = int(rv)
        rd = int(rd)
        if rv:
            assert self.pending, (
                f"沿 {now} 之后：reg_rvalid=1（rdata={rd:#018x}），但没有未应答的读（多余的 rvalid 脉冲；"
                f"每个读应恰有一拍 rvalid，复位沿采到的读不应答）")
            e, addr, exp, want, what = self.pending.popleft()
            lat = now - e + 1
            self.latencies[lat] += 1
            self.answered += 1
            if addr == A_RESULT:
                msg = (f"沿 {e} 发出的读 RESULT（INSN={self.dut_insn_hint(exp)}）{what}：读到 {fmt_result(rd)}，"
                       f"应为 {fmt_result(exp)}（延迟 {lat} 拍）")
            else:
                msg = (f"沿 {e} 发出的读 地址 {addr:#07x} {what}：读到 {rd:#018x}，应为 {exp:#018x}（延迟 {lat} 拍）")
            assert rd == exp, msg
            if want is not None:
                assert rd == want, msg.replace(f"应为 {exp:#018x}", f"字面期望 {want:#018x}") + \
                    f"；字面期望 {want:#018x} 与参考模型 {exp:#018x} 不同"
        else:
            if self.check_idle:
                assert rd == 0, f"沿 {now} 之后：reg_rvalid=0 但 reg_rdata={rd:#018x}，spec §3 要求 rvalid 为低时 rdata=0"
        if self.pending:
            e = self.pending[0][0]
            assert now - e < TIMEOUT_CYCLES, (
                f"沿 {e} 发出的读 地址 {self.pending[0][1]:#07x} 在 {TIMEOUT_CYCLES} 拍内没有 reg_rvalid 应答")

    @staticmethod
    def dut_insn_hint(exp):
        return f"{(exp >> 48) & 0xFFFF:#06x}"

    async def drain(self):
        for _ in range(TIMEOUT_CYCLES + 4):
            if not self.pending:
                break
            await self.step()
        await self.step()                 # 再看一拍：不应有多余的 rvalid
        await self.step()
        assert not self.pending, "测试自身错误：drain 后仍有未应答的读"

    async def reset(self, cycles=4, during=None):
        """rst_n 低 cycles 个沿；during: 复位期间每拍发的读写（应被忽略）。"""
        for i in range(cycles):
            r, w = (during[i % len(during)] if during else (None, None))
            await self.step(read=r, write=w, rst=True)


def start(dut):
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    clk = Clock(dut.clk, 10, unit="ns")
    clk.start(start_high=False)
    return clk


# =====================================================================================
# FUNC
# =====================================================================================
@cocotb.test()
async def test_func(dut):
    """穷举 65536 个编码：写 INSN、下一拍读 RESULT，全部 64 位与参考模型相同；再直接检查 64 个锚点。"""
    anchors = _anchors()
    assert len(anchors) == 64, f"spec/anchors.json 应有 64 个锚点，读到 {len(anchors)}"
    bad = rvc_ref.check_anchors(anchors)
    assert not bad, "参考模型与手算锚点不一致（先回规范核对）：" + "; ".join(bad[:5])
    for a in anchors:   # 锚点本身的自洽：result 的拼接
        r = int(a["result"], 16)
        assert r == (int(a["insn16"], 16) << 48) | (int(a["illegal"]) << 32) | int(a["insn32"], 16), \
            f"锚点 {a['insn16']} 的 result 不是 insn16<<48|illegal<<32|insn32"
    anchor_by_code = {int(a["insn16"], 16): a for a in anchors}

    clk = start(dut)
    bus = Bus(dut)
    try:
        await bus.reset(4)
        order = list(range(1, 0x10000)) + [0]
        n_checked = 0
        for c in order:
            await bus.step(write=(A_INSN, c))
            a = anchor_by_code.get(c)
            await bus.step(read=A_RESULT,
                           want=int(a["result"], 16) if a else None,
                           what=f"[锚点 {a['what']}]" if a else f"[穷举 INSN={c:#06x}]")
            n_checked += 1
        # 锚点再跑一遍：随机顺序、随机间隔（0..3 拍空闲），写入值的高位为 0
        rng = random.Random(0x5256)
        order_a = list(anchors)
        rng.shuffle(order_a)
        for a in order_a:
            c = int(a["insn16"], 16)
            await bus.step(write=(A_INSN, c))
            for _ in range(rng.randrange(4)):
                await bus.step()
            await bus.step(read=A_RESULT, want=int(a["result"], 16), what=f"[锚点 {a['what']}]")
            n_checked += 1
        await bus.drain()
        assert bus.answered == n_checked == 65536 + 64, (
            f"测试自身检查：应比较 {65536 + 64} 次 RESULT，实际应答 {bus.answered}、发出 {n_checked}")
        dut._log.info(f"test_func: {n_checked} 次 RESULT 读全部相同；读延迟分布 {dict(bus.latencies)}")
    finally:
        clk.stop()


# =====================================================================================
# REGMAP
# =====================================================================================
@cocotb.test()
async def test_regmap(dut):
    """spec §2–§4 的定向检查：复位值、ID、INSN 只取 [15:0]、只读寄存器写无效、WR_COUNT 增量、其余地址、
    读延迟 1 拍且恰一拍 rvalid、rvalid 低时 rdata=0、背靠背读、同拍读写、中途复位。"""
    clk = start(dut)
    bus = Bus(dut, check_idle_rdata=True)
    try:
        # 1. 复位期间发读写：都应被忽略（不应答、不写入、不计数）
        # 最后一个复位沿带一个 INSN 写：复位沿上的写必须被忽略，不能靠之后的复位沿再清掉
        await bus.reset(6, during=[(A_ID, None), (None, (A_INSN, 0x1234)), (A_INSN, (A_INSN, 0x852E)),
                                   (A_WRCNT, None), (A_RESULT, None), (None, (A_INSN, 0xFFFF))])
        # 2. 复位释放后的第一个沿起就读复位值（字面期望）
        resets = [(A_ID, ID_VALUE), (A_INSN, 0), (A_RESULT, RESULT_RESET), (A_WRCNT, 0), (4, 0), (0x10001, 0)]
        for a, v in resets:
            await bus.step(read=a, want=v, what="[复位值]")
        # 3. INSN 只取 [15:0]；RESULT 跟随；WR_COUNT +1
        await bus.step(write=(A_INSN, 0xFFFFFFFFFFFF852E))
        await bus.step(read=A_INSN, want=0x852E, what="[INSN 只取 wdata[15:0]]")
        await bus.step(read=A_RESULT, want=0x852E000000B00533, what="[C.MV x10,x11]")
        await bus.step(read=A_WRCNT, want=1, what="[一次 INSN 写后]")
        await bus.step(write=(A_INSN, 0xA5A5_0000_0000_0005))
        await bus.step(read=A_INSN, want=0x0005, what="[INSN 只取 wdata[15:0]]")
        await bus.step(read=A_RESULT, want=0x0005000000100013, what="[HINT C.NOP imm=1]")
        # 4. 对 ID、RESULT、WR_COUNT 写入无效（INSN、WR_COUNT 不变）
        for a in (A_ID, A_RESULT, A_WRCNT):
            for v in (0, MASK64, 0x0123456789ABCDEF, 0x852E):
                await bus.step(write=(a, v))
        await bus.step(read=A_ID, want=ID_VALUE, what="[写 ID 后]")
        await bus.step(read=A_INSN, want=0x0005, what="[写只读寄存器后 INSN 不变]")
        await bus.step(read=A_RESULT, want=0x0005000000100013, what="[写 RESULT 后]")
        await bus.step(read=A_WRCNT, want=2, what="[写其他寄存器不计数]")
        # 5. 其余地址：写入（各不同的非零值）无效，读 0；之后 0..3 不变
        for i, a in enumerate(OTHER_ADDRS):
            await bus.step(write=(a, 0x1000 + i if i % 2 else MASK64 - i))
        for a in OTHER_ADDRS:
            await bus.step(read=a, want=0, what="[其余地址读 0]")
        for a, v in ((A_ID, ID_VALUE), (A_INSN, 0x0005), (A_RESULT, 0x0005000000100013), (A_WRCNT, 2)):
            await bus.step(read=a, want=v, what="[写其余地址后]")
        # 6. WR_COUNT：同值重复写、背靠背写，每次 +1
        for _ in range(5):
            await bus.step(write=(A_INSN, 0x0005))
        await bus.step(read=A_WRCNT, want=7, what="[同值重复写 5 次]")
        for v in (0x0040, 0x1FFC, 0x5D64):
            await bus.step(write=(A_INSN, v))
        await bus.step(read=A_WRCNT, want=10, what="[背靠背写 3 次]")
        await bus.step(read=A_RESULT, want=0x5D64000007C52483, what="[背靠背写后]")
        # 7. 写后零间隔读：沿 k 写，沿 k+1 读看到新值
        await bus.step(write=(A_INSN, 0x9002))
        await bus.step(read=A_RESULT, want=0x9002000000100073, what="[写后下一拍读 RESULT，C.EBREAK]")
        await bus.step(write=(A_INSN, 0x0013))
        await bus.step(read=A_INSN, want=0x0013, what="[写后下一拍读 INSN]")
        await bus.step(write=(A_INSN, 0x8082))
        await bus.step(read=A_WRCNT, want=13, what="[写后下一拍读 WR_COUNT]")
        # 8. 同拍读写（同一地址）：写生效，读返回旧值
        await bus.step(read=A_INSN, write=(A_INSN, 0x6185), want=0x8082, what="[同拍写 INSN 读 INSN：旧值]")
        await bus.step(read=A_INSN, want=0x6185, what="[同拍读写之后：新值]")
        await bus.step(read=A_RESULT, want=0x61850000000011B7, what="[同拍读写之后 RESULT]")
        await bus.step(read=A_WRCNT, write=(A_WRCNT, 0), want=14, what="[同拍写读 WR_COUNT]")
        await bus.step(read=A_RESULT, write=(A_RESULT, 0), want=0x61850000000011B7, what="[同拍写读 RESULT]")
        await bus.step(read=A_ID, write=(A_ID, 0), want=ID_VALUE, what="[同拍写读 ID]")
        await bus.step(read=0x10001, write=(0x10001, 0x7777), want=0, what="[同拍写读 0x10001]")
        await bus.step(read=A_INSN, want=0x6185, what="[写 0x10001 后 INSN 不变]")
        await bus.step(read=A_WRCNT, want=14, what="[同拍读写的写只计 INSN]")
        # 同拍写 INSN 读 INSN 连续 4 拍：每拍读到上一拍写入的值
        prev = 0x6185
        for v in (0x0001, 0xFFFF, 0x0000, 0x7101):
            await bus.step(read=A_INSN, write=(A_INSN, v), want=prev, what="[连续同拍读写 INSN]")
            prev = v
        await bus.step(read=A_RESULT, want=0x71010000E0010113, what="[连续同拍读写后 RESULT]")
        await bus.step(read=A_WRCNT, want=18, what="[连续同拍读写 4 次后]")
        # 9. 背靠背读：连续 96 拍每拍一个读
        cyc = [A_ID, A_INSN, A_RESULT, A_WRCNT, 4, 0x20002, 0x3FFFF, 0x10000]
        for i in range(96):
            await bus.step(read=cyc[i % len(cyc)], what="[背靠背读]")
        # 10. 中途复位：先空闲 2 拍，复位 3 拍，释放后立即读复位值
        await bus.step()
        await bus.step()
        await bus.reset(3, during=[(None, None), (A_ID, None), (None, (A_INSN, 0x6185))])
        for a, v in resets:
            await bus.step(read=a, want=v, what="[中途复位后的复位值]")
        await bus.step(write=(A_INSN, 0x9C41))
        await bus.step(read=A_RESULT, want=0x9C41000100000000, what="[复位后写 INSN，保留槽]")
        await bus.step(read=A_WRCNT, want=1, what="[复位后写一次]")
        await bus.drain()
        assert set(bus.latencies) == {1}, f"spec §3 规定读延迟固定 1 拍，实测分布 {dict(bus.latencies)}"
        assert bus.answered > 150, f"测试自身检查：应答 {bus.answered} 次"
        METRICS["read_latency_cycles"] = 1
    finally:
        clk.stop()


@cocotb.test()
async def test_regmap__random(dut):
    """随机总线流量（读、写、同拍读写、空闲，地址取 0..3、别名与随机 18 位地址，写入值随机 64 位），
    每拍检查 rvalid/rdata；其间插入几次中途复位（复位前后留空闲拍）。"""
    clk = start(dut)
    bus = Bus(dut, check_idle_rdata=True)
    rng = random.Random(0xC0FFEE)
    try:
        await bus.reset(3)
        addrs = [A_ID, A_INSN, A_RESULT, A_WRCNT] * 6 + OTHER_ADDRS
        n = 30000
        for i in range(n):
            if i in (9000, 21000):
                await bus.step()
                await bus.step()
                await bus.reset(rng.randrange(1, 4), during=[(None, (A_INSN, rng.getrandbits(64)))])
                continue
            r = rng.random()
            a = rng.choice(addrs) if rng.random() < 0.95 else rng.randrange(1 << 18)
            # INSN 写的值：一半取 16 位随机加随机高位，一半取锚点附近的整 64 位随机值
            wv = rng.getrandbits(64)
            if r < 0.30:
                await bus.step(read=a)
            elif r < 0.55:
                await bus.step(write=(a, wv))
            elif r < 0.75:
                await bus.step(write=(A_INSN, wv))
            elif r < 0.90:
                await bus.step(read=a, write=(a, wv))
            else:
                await bus.step()
        await bus.drain()
        assert set(bus.latencies) == {1}, f"spec §3 规定读延迟固定 1 拍，实测分布 {dict(bus.latencies)}"
        assert bus.answered > 10000, f"测试自身检查：应答 {bus.answered} 次"
    finally:
        clk.stop()


@cocotb.test()
async def test_regmap__count(dut):
    """WR_COUNT 越过 16 位进位：70000 次背靠背写 INSN，在计数 0xFFFF、0x10000、0x10001 附近与最后读 WR_COUNT。"""
    clk = start(dut)
    bus = Bus(dut, check_idle_rdata=True)
    rng = random.Random(7)
    try:
        await bus.reset(3)
        marks = {0xFF, 0x100, 0xFFFF, 0x10000, 0x10001}
        for i in range(1, 70001):
            await bus.step(write=(A_INSN, rng.getrandbits(64)))
            if i in marks:
                await bus.step(read=A_WRCNT, want=i, what=f"[第 {i} 次 INSN 写之后]")
        await bus.step(read=A_WRCNT, want=70000, what="[70000 次 INSN 写之后]")
        await bus.step(read=A_RESULT, what="[最后一次写的结果]")
        await bus.drain()
        assert bus.answered == len(marks) + 2
    finally:
        clk.stop()
