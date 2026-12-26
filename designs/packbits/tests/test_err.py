"""ERR：解码时截断报 ERR_TRUNC（STATUS 0x106），输出将超过 OUT_MAX 报 ERR_OVER（0x10A），超长先判；
出错时 OUT_LEN 是出错段之前各完整段的字节数，OUT_BUF 只有这些字节（其后读 0）。按合同的判错规则（spec §6）。

覆盖：D1–D15；每个控制字节（字面 0x00..0x7F、重复 0x81..0xFF）× {无前缀, 有前缀} × 截断位置（只剩控制字节在流末尾、
缺一半、缺 1）、OUT_MAX 差 1 / 恰等 / 段后还有段、既超长又截断；OUT_MAX=0；0x80 在截断段前后和作为数据；
OUT_MAX 4096 恰好写满再多一段；8192 字节输入最末尾截断；随机流。出错之后下一次操作要正常（状态被改写）。
"""
import random

import cocotb

import pb_ref as ref
import pb_cases as pc
from pb_bus import Unit

TOP = "packbits"
METRICS = {}

N_FUZZ = 1500


@cocotb.test()
async def test_err__fixed(dut):
    """spec §6.1 的 D1–D15，每个之后再跑一个正常解码，确认错误位被下一次启动清掉。"""
    assert ref.selfcheck()
    u = Unit(dut)
    await u.start()
    rng = random.Random(5)
    for vid, s, om, res, st, out in ref.DEC_VECTORS:
        await u.decode(s, om, f"{vid} ({s.hex()} OUT_MAX {om})", rng)
        assert u.m.status == st and u.m.out == out
        await u.decode(b"\x01\x10\x20", 2, f"after {vid}: normal decode", rng)


@cocotb.test()
async def test_err__systematic(dut):
    """每种控制字节、每种边界位置上的截断和超长（pb_cases.err_cases）。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(77)
    cases = pc.err_cases(rng)
    counts = {}
    for i, (name, s, om) in enumerate(cases):
        await u.decode(s, om, f"err {i} {name} (stream {len(s)} B, OUT_MAX {om})", rng)
        k = {0x102: "ok", 0x106: "trunc", 0x10A: "over"}[u.m.status]
        counts[k] = counts.get(k, 0) + 1
    assert counts.get("trunc", 0) > 500 and counts.get("over", 0) > 1000, f"case mix {counts}"
    METRICS["systematic_cases"] = len(cases)
    dut._log.info(f"systematic: {len(cases)} cases {counts}, {u.stats}")


@cocotb.test()
async def test_err__fuzz(dut):
    """随机流（合法、任意位置截断、尾部加垃圾）× 随机 OUT_MAX（等于、差 1、差很多、更大、0..4096 随机）。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(31337)
    counts = {}
    for i in range(N_FUZZ):
        s, om = pc.fuzz_err_case(rng)
        await u.decode(s, om, f"fuzz {i} (stream {len(s)} B, OUT_MAX {om})", rng)
        k = {0x102: "ok", 0x106: "trunc", 0x10A: "over"}[u.m.status]
        counts[k] = counts.get(k, 0) + 1
        if i % 50 == 0:
            # 出错之后换编码，再换回解码：OP_DEC 和错误位随每次启动改写
            d = pc.mixed_runs(rng, rng.randint(0, 200))
            await u.encode(d, f"fuzz {i}: encode between decodes", rng)
    dut._log.info(f"fuzz: {counts}, {u.stats}")
