"""LIMITS：长度超出缓冲的启动被拒收（spec §4）：编码 IN_LEN > 4096、解码 IN_LEN > 8192 或 OUT_MAX > 4096，
按整个 64 位值判断（高位置位的大值也拒收）。拒收在沿 s 当拍完成：沿 s+1 起 STATUS = 0x012|B、OUT_LEN = 0、
OUT_BUF 全读 0、OP_COUNT +1、不处理数据（下一次合法操作的结果照常）。边界值 4096 / 8192 / 4096 被接受。

每次拒收之前先跑一个有输出的正常操作，所以拒收把 OUT_LEN、OUT_BUF 从非 0 清成 0、STATUS 改成 0x012|B 都是可见的变化。
另外：IN_LEN、OUT_MAX 64 位读回；CTRL 的 00/11 被忽略、其余位不看；忙时 IN_LEN、OUT_MAX、IN_BUF、CTRL 的写被忽略（R4）。
"""
import random

import cocotb

import pb_ref as ref
import pb_cases as pc
from pb_bus import Unit, fmt

TOP = "packbits"
METRICS = {}

ALL1 = (1 << 64) - 1

ENC_REJECT = [4097, 4098, 5000, 8192, 8193, 0xFFFF, 1 << 32, (1 << 32) | 1, (1 << 32) | 4096,
              1 << 63, (1 << 63) | 16, ALL1, 1 << 13, 1 << 12 | 1]
DEC_IN_REJECT = [8193, 8194, 0x10000, 1 << 32, (1 << 32) | 5, (1 << 40) | 8192, 1 << 63, ALL1]
DEC_OM_REJECT = [4097, 4098, 8192, 1 << 16, 1 << 32, (1 << 32) | 4, (1 << 48) | 100, 1 << 63, ALL1]


async def _prime(u, rng, tag):
    """一个有输出的正常编码，让随后的拒收有可见的变化。"""
    d = pc.mixed_runs(rng, rng.randint(40, 300))
    await u.encode(d, f"{tag}: priming encode", rng)
    assert u.m.out_len > 0


async def _regs_readback(u, ctx):
    await u.check_reads([ref.R_IN_LEN, ref.R_OUT_MAX], ctx)


@cocotb.test()
async def test_limits__reject(dut):
    """spec §6.1 末尾的拒收固定向量，以及更多超限值（每个都在一次正常操作之后）。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(17)
    # 先在缓冲里放好合法数据：被拒收时不能处理它
    await u.load(pc.random_uniform(rng, 8192))
    n_rej = 0
    for vid, op, il, om, st in ref.LIMIT_VECTORS:
        await _prime(u, rng, vid)
        await u.load(pc.random_uniform(rng, 8192))
        await u.set_regs(in_len=il, out_max=om)
        await _regs_readback(u, f"{vid}: IN_LEN/OUT_MAX readback (64 bits)")
        r = await u.run(1 if op == "enc" else 2, f"{vid}", tail_words=40)
        assert r == "reject" and u.m.status == st
        n_rej += 1
    for il in ENC_REJECT:
        await _prime(u, rng, f"enc IN_LEN {il:#x}")
        await u.set_regs(in_len=il, out_max=rng.choice([0, 4096, ALL1]))
        await _regs_readback(u, f"enc IN_LEN {il:#x} readback")
        r = await u.run(1, f"enc IN_LEN {il:#x}", tail_words=40)
        assert r == "reject"
        n_rej += 1
    for il in DEC_IN_REJECT:
        await _prime(u, rng, f"dec IN_LEN {il:#x}")
        await u.set_regs(in_len=il, out_max=rng.choice([0, 1, 4096]))
        await _regs_readback(u, f"dec IN_LEN {il:#x} readback")
        r = await u.run(2, f"dec IN_LEN {il:#x}", tail_words=40)
        assert r == "reject"
        n_rej += 1
    for om in DEC_OM_REJECT:
        for il in (0, 3, 8192):
            await _prime(u, rng, f"dec OUT_MAX {om:#x}")
            await u.set_regs(in_len=il, out_max=om)
            await _regs_readback(u, f"dec OUT_MAX {om:#x} readback")
            r = await u.run(2, f"dec OUT_MAX {om:#x} IN_LEN {il}", tail_words=40)
            assert r == "reject"
            n_rej += 1
    # 两次拒收背靠背：OP_COUNT 各加 1，STATUS 跟着命令的 OP_DEC
    await u.set_regs(in_len=9000, out_max=0)
    await u.run(1, "back-to-back reject enc")
    await u.run(2, "back-to-back reject dec")
    await u.run(1, "back-to-back reject enc again")
    n_rej += 3
    METRICS["rejects"] = n_rej
    dut._log.info(f"rejects {n_rej}, {u.stats}")


@cocotb.test()
async def test_limits__accept_bounds(dut):
    """边界值被接受且照常处理：编码 IN_LEN 4096（OUT_MAX 不看）；解码 IN_LEN 8192 且 OUT_MAX 4096；
    以及拒收之后紧接一次合法操作，结果照常（拒收没有处理也没有破坏任何数据）。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(23)
    d = pc.mixed_runs(rng, 4096)
    await u.encode(d, "enc IN_LEN 4096 OUT_MAX 0", rng)
    for om in (4097, ALL1):
        await u.set_regs(in_len=4096, out_max=om)
        await u.run(1, f"enc IN_LEN 4096 with OUT_MAX {om:#x} (encode ignores OUT_MAX)")
    await u.encode(pc.all_diff(rng, 4096), "enc 4096 all-different (4128 out)", rng, tail_words=2)
    assert u.m.out_len == 4128
    # 解码 8192 字节输入、4096 输出
    out = bytes(rng.randrange(256) for _ in range(4096))
    s = bytearray()
    for j in range(0, 4096, 128):
        s += bytes([0x7F]) + out[j:j + 128]
    s = bytes(s) + b"\x80" * (8192 - len(s))
    await u.decode(s, 4096, "dec IN_LEN 8192 OUT_MAX 4096", rng)
    assert u.m.out == out
    await u.set_regs(out_max=4097)
    await u.run(2, "same stream, OUT_MAX 4097: reject", tail_words=600)
    await u.set_regs(out_max=4096)
    await u.run(2, "same stream again after the reject")
    await u.set_regs(in_len=8193)
    await u.run(2, "IN_LEN 8193: reject")
    await u.set_regs(in_len=8192)
    await u.run(2, "IN_LEN 8192 again")
    # 编码可以用到 4096，但 IN_LEN 4097 被拒，4096 照常
    await u.load(d)
    await u.set_regs(in_len=4097)
    await u.run(1, "enc IN_LEN 4097: reject", tail_words=600)
    await u.set_regs(in_len=4096)
    await u.run(1, "enc IN_LEN 4096 after reject")
    # 解码 OUT_MAX 4096、IN_LEN 0
    await u.set_regs(in_len=0, out_max=4096)
    await u.run(2, "dec IN_LEN 0 OUT_MAX 4096")
    # 解码 IN_LEN 5000（> 4096 但 ≤ 8192）被接受，编码同长被拒
    s5 = pc.legal_stream(rng, 4096, skip_p=0.3, max_in=5000)
    s5 = s5 + b"\x80" * (5000 - len(s5))
    await u.decode(s5, 4096, "dec IN_LEN 5000", rng)
    await u.run(1, "enc IN_LEN 5000: reject")
    dut._log.info(f"accept bounds: {u.stats}")


@cocotb.test()
async def test_limits__ctrl_and_busy(dut):
    """CTRL 只看 bit1:bit0：00 和 11 被忽略（什么都不变），其余位不看；忙时（R4）IN_LEN、OUT_MAX、IN_BUF、CTRL 的写被忽略。"""
    u = Unit(dut)
    await u.start()
    rng = random.Random(29)
    d = pc.mixed_runs(rng, 600)
    await u.encode(d, "first encode", rng)
    for ctrl in (0, 3, 0x4, 0x7, 0xFFFF_FFFF_FFFF_FFFC, ALL1):
        await u.run(ctrl, f"CTRL {ctrl:#x} ignored")
    await u.run(0xFFFF_FFFF_FFFF_FFFD, "CTRL ...FD = encode")
    s = ref.encode(d)
    await u.load(s)
    await u.set_regs(in_len=len(s), out_max=len(d))
    await u.run(0x8000_0000_0000_0006, "CTRL 0x8..06 = decode")
    assert u.m.out == d
    for ctrl in (0, 3):
        await u.run(ctrl, f"CTRL {ctrl} after decode ignored")
    # 忙时的写：编码 4096 字节，CTRL 之后紧跟（沿 s+2 起）写 IN_LEN、OUT_MAX、IN_BUF[0]、CTRL=2，再读 STATUS
    big = pc.random_uniform(rng, 4096)
    await u.load(big)
    await u.set_regs(in_len=4096, out_max=100)
    w0 = int.from_bytes(big[:8], "little") ^ ALL1
    extra = [("w", ref.R_IN_LEN, 3), ("w", ref.R_OUT_MAX, 9), ("w", ref.IN_BUF0, w0),
             ("w", ref.R_CTRL, 2), ("w", ref.R_CTRL, 1), ("r", ref.R_STATUS)]
    await u.run(1, "4096 encode with writes while busy", busy_extra=extra)
    last_w = u.last["wedges"][-1]
    assert u.last["lo"] >= last_w - 1, (
        f"test premise: busy writes up to edge {last_w} need BUSY seen up to edge {last_w - 1}, "
        f"busy only seen to edge {u.last['lo']} (start at edge {u.last['s']})")
    await _regs_readback(u, "after busy writes: IN_LEN 4096 and OUT_MAX 100 kept (R4)")
    # IN_BUF[0] 没被改：再编一次结果相同；只一次操作（忙时的 CTRL 没有排队）
    await u.run(1, "re-encode: IN_BUF unchanged by the busy write")
    # 解码时同样
    s = ref.encode(big)
    await u.load(s)
    await u.set_regs(in_len=len(s), out_max=4096)
    extra = [("w", ref.R_OUT_MAX, 0), ("w", ref.R_IN_LEN, 1), ("w", ref.IN_BUF0 + 1, 0),
             ("w", ref.R_CTRL, 1), ("r", ref.R_STATUS)]
    await u.run(2, "decode with writes while busy", busy_extra=extra)
    assert u.last["lo"] >= u.last["wedges"][-1] - 1, "test premise: decode not busy long enough"
    assert u.m.out == big
    await _regs_readback(u, "after busy writes in decode")
    await u.run(2, "re-decode")
    dut._log.info(f"ctrl/busy: {u.stats}")
