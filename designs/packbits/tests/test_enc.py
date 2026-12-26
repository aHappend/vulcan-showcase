"""ENC：编码结果和输出长度与 spec §5 的贪心参考编码器逐字节相同（顶层 packbits，softreg 端口）。

每段：写 IN_BUF（最后一个字超出 IN_LEN 的字节填垃圾）、IN_LEN、CTRL=1；沿 s+1 读 STATUS 必须是忙（0x001），
随后几个读要么是忙态要么是完成态且单调（§4）；轮询到 DONE，最晚在沿 s+8·IN_LEN+64 必须完成；
再读 STATUS(0x002)、OUT_LEN、OP_COUNT(+1) 和全部 OUT_BUF 字（多读一个字：超出 OUT_LEN 的字节读 0）。
总线每个读都按 R1 检查：沿 r+2 应答、恰好一拍、其余时刻 rvalid=0。
"""
import random

import cocotb

import pb_ref as ref
import pb_cases as pc
from pb_bus import Unit, fmt

TOP = "packbits"
METRICS = {}

N_RANDOM = 2600


async def _reset_values(u):
    """复位值（§3）和非法索引读 0：放在会做事的测试里（全 0 的常数本身在 null 设计上也成立）。"""
    m = u.m
    addrs = [ref.R_ID, ref.R_CTRL, ref.R_IN_LEN, ref.R_OUT_MAX, ref.R_STATUS, ref.R_OUT_LEN, ref.R_OP_COUNT,
             7, 8, 0x3FF, ref.IN_BUF0, ref.IN_BUF0 + 1023, ref.OUT_BUF0, ref.OUT_BUF0 + 515,
             ref.OUT_BUF0 + 516, ref.OUT_BUF0 + 1023, 0xC00, 0x1FFFF, 0x3FFFF]
    vals, _ = await u.bus.xfer([("r", a) for a in addrs])
    for a, (e, v) in zip(addrs, vals):
        want = m.read(a)
        assert v == want, f"after reset: index {a:#x} read {fmt(v)} at edge {e}, want {fmt(want)} (spec §3)"


@cocotb.test()
async def test_enc__fixed(dut):
    """spec §5.1 的 E1–E18（用户确认的 6 个例子、长度 0 和 1、128 切断边界、4096 满长）。"""
    assert ref.selfcheck()
    u = Unit(dut)
    await u.start()
    await _reset_values(u)
    rng = random.Random(7)
    for vid, inp, want in ref.ENC_VECTORS:
        assert ref.encode(inp) == want
        await u.encode(inp, f"{vid} (len {len(inp)})", rng)
        assert u.m.out_len == len(want)
    # 再跑一遍（缓冲里残留着上一段的数据）
    for vid, inp, want in reversed(ref.ENC_VECTORS):
        await u.encode(inp, f"{vid} again", rng)
    dut._log.info(f"fixed: {u.stats}")


@cocotb.test()
async def test_enc__classes(dut):
    """每类（全相同、全不同、两两不同、混合、随机）× 每个边界长度（0、1、2、3、127..132、255..258、4095、4096…）。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(11)
    n = 0
    for L in pc.BOUNDARY_LENGTHS:
        for cls in ("same", "diff", "mixed", "litb", "rand", "small"):
            d = pc.CLASSES[cls](rng, L)
            await u.encode(d, f"class {cls} len {L}", rng, tail_words=2)
            n += 1
        if L <= 256:
            d = pc.all_distinct(rng, L)
            await u.encode(d, f"distinct len {L}", rng)
            n += 1
    # 游程长度正好落在 1..300 的每个边界上，单独一段
    for r in pc.RUN_EDGES:
        for pre in (0, 1, 2, 126, 127):
            d = pc.all_diff(rng, pre) + bytes([0xA5]) * r + pc.all_diff(rng, 3)
            d = bytes(x if x != 0xA5 else 0x5A for x in d[:pre]) + d[pre:]
            await u.encode(d, f"run {r} after {pre} literal bytes", rng)
            n += 1
    METRICS["class_segments"] = n
    dut._log.info(f"classes: {n} segments, {u.stats}")


@cocotb.test()
async def test_enc__random(dut):
    """几千段随机数据（六类轮流、长度 0..4096 混合分布）；每 8 段再只改 IN_LEN 编一次缓冲的前缀。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(2026)
    segs = pc.segments(rng, N_RANDOM)
    total = 0
    for i, (name, cls, d) in enumerate(segs):
        await u.encode(d, f"seg {i} {name} (len {len(d)})", rng, read_all=True)
        total += len(d)
        if i % 8 == 7 and len(d) > 1:
            k = rng.randint(0, len(d) - 1)
            await u.set_regs(in_len=k)       # IN_BUF 不变，只改 IN_LEN（§3：IN_LEN 之外的字节不参与）
            await u.run(1, f"seg {i} prefix {k} of {len(d)}")
    METRICS["random_segments"] = len(segs)
    dut._log.info(f"random: {len(segs)} segments, {total} bytes, {u.stats}")
