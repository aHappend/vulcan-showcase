"""DEC：合法的 PackBits 流解出的字节和 OUT_LEN 与 spec §6 的格式定义逐字节相同；每段编码结果送回解码器还原原数据。

解码流程同编码：写 IN_BUF、IN_LEN、OUT_MAX、CTRL=2；沿 s+1 必须忙（0x101）；轮询到完成，
最晚在沿 s+8·(IN_LEN+OUT_LEN)+64；读 STATUS(0x102)、OUT_LEN、OP_COUNT(+1)、全部 OUT_BUF 字。
"""
import random

import cocotb

import pb_ref as ref
import pb_cases as pc
from pb_bus import Unit

TOP = "packbits"
METRICS = {}

N_ROUNDTRIP = 1500
N_LEGAL = 1500


@cocotb.test()
async def test_dec__fixed(dut):
    """spec §6.1 里正常结束的固定向量和格式本身的典型流（控制字节 0、0x7F、0x81、0xFF、0x80 跳过）。"""
    assert ref.selfcheck()
    u = Unit(dut)
    await u.start()
    rng = random.Random(3)
    for vid, s, om, res, st, out in ref.DEC_VECTORS:
        if res == "ok":
            await u.decode(s, om, f"{vid}", rng)
            assert u.m.status == st and u.m.out == out
    typical = [
        bytes([0x00, 0x99]),
        bytes([0x7F]) + bytes(range(128)),
        bytes([0x81, 0x5A]),
        bytes([0xFF, 0x00]),
        bytes([0x80, 0x80, 0x01, 0x80, 0x80, 0x80]),       # 0x80 作为数据和作为跳过
        bytes([0xFF, 0x80, 0x80]),                         # 重复 0x80 两次，再跳过
        bytes([0x80]) * 100,
        b"",
    ]
    for i, s in enumerate(typical):
        r, o = ref.decode(s, 4096)
        assert r == "ok"
        for om in (len(o), 4096):
            await u.decode(s, om, f"typical {i} OUT_MAX {om}", rng)
    # 所有 256 个控制字节各一段（0x80 跳过），每个都在 OUT_MAX = 输出长度上
    for c in range(256):
        need = pc.ctrl_need(c) if c != 0x80 else 0
        s = bytes([c]) + bytes(rng.randrange(256) for _ in range(need))
        o = ref.decode(s, 4096)[1]
        await u.decode(s, len(o), f"control {c:#04x} alone", rng)


@cocotb.test()
async def test_dec__roundtrip(dut):
    """每段原数据：在单元上编码，把读回的编码流写回解码输入（OUT_MAX = 原长），解出的必须是原数据。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(99)
    segs = pc.segments(rng, N_ROUNDTRIP)
    for i, (name, cls, d) in enumerate(segs):
        await u.encode(d, f"rt seg {i} {name} encode (len {len(d)})", rng)
        enc = u.m.out          # 已与单元读出的 OUT_BUF 逐字比对过（check_final），即单元给出的编码流
        await u.decode(enc, len(d), f"rt seg {i} {name} decode (stream {len(enc)} B)", rng)
        assert u.m.out == d and u.m.status == 0x102, f"rt seg {i}: model round trip broken"
        if i % 10 == 3:
            # OUT_MAX 比原长大（不影响结果）
            await u.set_regs(out_max=min(4096, len(d) + rng.randint(1, 500)))
            await u.run(2, f"rt seg {i} decode again with larger OUT_MAX")
    METRICS["roundtrip_segments"] = len(segs)
    dut._log.info(f"roundtrip: {len(segs)} segments, {u.stats}")


@cocotb.test()
async def test_dec__legal_streams(dut):
    """随机拼出的合法流（字面段 1..128、重复段 2..128、任意位置夹 0x80、非贪心的切法），OUT_MAX 等于或大于输出。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(4242)
    for i in range(N_LEGAL):
        tgt = rng.choice([rng.randint(0, 64), rng.randint(0, 600), rng.randint(0, 4096)])
        s = pc.legal_stream(rng, tgt, skip_p=rng.choice([0.0, 0.02, 0.2]))
        r, o = ref.decode(s, 4096)
        assert r == "ok"
        om = rng.choice([len(o), len(o), 4096, min(4096, len(o) + rng.randint(1, 100))])
        await u.decode(s, om, f"legal {i} (stream {len(s)} B, out {len(o)}, OUT_MAX {om})", rng)
    # 大输入：8192 字节、输出 4096（§4 最坏的拍数），和 8192 字节全是 0x80
    big_out = bytes(rng.randrange(256) for _ in range(4096))
    s = bytearray()
    for j in range(0, 4096, 128):
        s += bytes([0x7F]) + big_out[j:j + 128]
    s += b"\x80" * (8192 - len(s))
    s = bytes(s)
    assert len(s) == 8192 and ref.decode(s, 4096) == ("ok", big_out)
    await u.decode(s, 4096, "8192-byte stream, 4096 out")
    # 0x80 夹在字面段之间
    s2 = bytearray()
    for j in range(0, 4096, 128):
        s2 += b"\x80" * 4 + bytes([0x7F]) + big_out[j:j + 128] + b"\x80" * 4
    s2 = bytes(s2[:8192])
    await u.decode(s2, 4096, "4096 out with 0x80 between segments")
    await u.decode(b"\x80" * 8192, 0, "8192 x 0x80, OUT_MAX 0")
    await u.decode(b"\x81\x33" * 32, 4096, "32 x 128-byte runs = 4096 out")
    dut._log.info(f"legal: {u.stats}")
