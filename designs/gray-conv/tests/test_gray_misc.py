"""gray_conv：边界值（CONV_EDGE）、回绕（CNT_WRAP），以及不以要求命名的寄存器表、复位、地址译码和混合流量检查。

全部通过端口驱动（tests/gray_bench.py 的逐拍检查器：每个读恰好 1 拍应答、无读的拍 rvalid/rdata 为 0）。
"""
import random

import cocotb

import gray_ref as ref
from gray_bench import Bench

TOP = "gray_conv"


async def _bench(dut):
    ref.selfcheck()
    b = Bench(dut)
    await b.start()
    await b.reset()
    return b


@cocotb.test()
async def test_conv_edge(dut):
    """CONV_EDGE：全 0、全 1、64 个单个位为 1 的值，两种转换，每个都按沿 t 写、沿 t+1 读，并与字面期望比较。"""
    b = await _bench(dut)
    got = {"b2g": set(), "g2b": set()}

    def on_resp(tag, addr, value):
        if tag is not None:
            got[tag[0]].add(tag[1])

    b.on_response = on_resp
    edges = ref.edge_values()
    assert len(edges) == 66

    def lit_b2g(v):
        if v == 0:
            return 0
        if v == ref.MASK64:
            return 0x8000_0000_0000_0000
        i = v.bit_length() - 1
        return (1 << i) | (1 << (i - 1)) if i else 1

    def lit_g2b(v):
        if v == 0:
            return 0
        if v == ref.MASK64:
            return 0xAAAA_AAAA_AAAA_AAAA
        return (1 << v.bit_length()) - 1

    # 两遍：升序、降序（相邻边界值之间每一位都翻转过），中间穿插全 1 <-> 全 0
    for order in (edges, list(reversed(edges))):
        for v in order:
            await b.write(ref.B2G_IN, v)
            await b.read(ref.B2G_OUT, tag=("b2g", v), expect=lit_b2g(v))
            await b.write(ref.G2B_IN, v)
            await b.read(ref.G2B_OUT, tag=("g2b", v), expect=lit_g2b(v))
            await b.read(ref.B2G_IN, expect=v)
            await b.read(ref.G2B_IN, expect=v)
        # 同时装两个输入，再背靠背读两个结果
        for v in order:
            await b.write(ref.B2G_IN, v)
            await b.write(ref.G2B_IN, v ^ ref.MASK64 if v in (0, ref.MASK64) else v)
            await b.read(ref.G2B_OUT)
            await b.read(ref.B2G_OUT, expect=lit_b2g(v))
    await b.flush()
    assert len(got["b2g"]) == 66 and len(got["g2b"]) == 66, (
        f"边界值检查数：b2g {len(got['b2g'])}、g2b {len(got['g2b'])}，各应为 66")


@cocotb.test()
async def test_cnt_wrap(dut):
    """CNT_WRAP：Gray 0x80000000（二进制 0xFFFFFFFF）再步进一次回绕到 0，只差一位，之后 0x1, 0x3, 0x2, ...。"""
    b = await _bench(dut)
    st = {"last": None, "wraps": 0, "steps": 0}

    def on_resp(tag, addr, value):
        if addr != ref.CNT_VALUE:
            return
        if tag == "step":
            d = ref.popcount(st["last"] ^ value)
            assert d == 1, f"步进：0x{st['last']:08x} -> 0x{value:08x} 相差 {d} 位，应恰好 1 位"
            st["steps"] += 1
            if st["last"] == 0x8000_0000 and value == 0:
                st["wraps"] += 1
        st["last"] = value

    b.on_response = on_resp
    # 直接设 0x80000000，步进一次（沿 t 写 STEP、沿 t+1 读）
    await b.write(ref.CNT_SET, 0x8000_0000)
    await b.read(ref.CNT_VALUE, expect=0x8000_0000)
    await b.write(ref.CNT_STEP, ref.MASK64)
    await b.read(ref.CNT_VALUE, tag="step", expect=0x0)
    for want in (0x1, 0x3, 0x2, 0x6, 0x7, 0x5, 0x4, 0xC):
        await b.write(ref.CNT_STEP, 0)
        await b.read(ref.CNT_VALUE, tag="step", expect=want)
    # 从二进制 0xFFFFFFFF - 49 起步进 100 次：回绕前 49 步、回绕后 50 步
    await b.write(ref.CNT_SET, ref.gray(0xFFFF_FFFF - 49, 32))
    await b.read(ref.CNT_VALUE, expect=ref.gray(0xFFFF_FFFF - 49, 32))
    for k in range(1, 101):
        await b.write(ref.CNT_STEP, k * 0x9E37_79B9_7F4A_7C15)
        want = ref.gray((0xFFFF_FFFF - 49 + k) & ref.MASK32, 32)
        if k == 49:
            assert want == 0x8000_0000
        if k == 50:
            assert want == 0
        await b.read(ref.CNT_VALUE, tag="step", expect=want)
    # 背靠背：设 0x80000000，连写两次 STEP，下一拍读 0x1
    await b.write(ref.CNT_SET, 0x8000_0000)
    await b.write(ref.CNT_STEP, 0)
    await b.write(ref.CNT_STEP, 0)
    await b.read(ref.CNT_VALUE, expect=0x1)
    # 从清零开始数满一圈的末端不现实（2^32 步）；用设置值 0x80000001（二进制 0xFFFFFFFE）走两步再回绕一次
    await b.write(ref.CNT_SET, 0x8000_0001)
    await b.read(ref.CNT_VALUE, expect=0x8000_0001)
    for want in (0x8000_0000, 0x0, 0x1):
        await b.write(ref.CNT_STEP, 0)
        await b.read(ref.CNT_VALUE, tag="step", expect=want)
    await b.flush()
    assert st["wraps"] == 3, f"看到 {st['wraps']} 次回绕 0x80000000 -> 0，应为 3"
    assert st["steps"] == 112, f"检查了 {st['steps']} 步，应为 112"


@cocotb.test()
async def test_regmap(dut):
    """寄存器表：复位值、ID 常数、输入读回 64 位、写只读寄存器无效、只写寄存器读 0 且无副作用、未定义索引读 0 写无效。"""
    rng = random.Random(ref.SEED_SIM + 2)
    b = await _bench(dut)
    for a in ref.DEFINED:
        await b.read(a, expect=ref.ID_VALUE if a == ref.ID else 0)
    x, y, z = rng.getrandbits(64), rng.getrandbits(64), rng.getrandbits(32)
    await b.write(ref.B2G_IN, x)
    await b.write(ref.G2B_IN, y)
    await b.write(ref.CNT_SET, z)
    await b.write(ref.CNT_STEP, 0)
    want = {ref.ID: ref.ID_VALUE, ref.B2G_IN: x, ref.B2G_OUT: ref.b2g(x), ref.G2B_IN: y, ref.G2B_OUT: ref.g2b(y),
            ref.CNT_VALUE: ref.gray((ref.bin_of_gray(z, 32) + 1) & ref.MASK32, 32),
            ref.CNT_CLEAR: 0, ref.CNT_SET: 0, ref.CNT_STEP: 0}

    async def check_all():
        for a in ref.DEFINED:
            await b.read(a, expect=want[a])

    await check_all()
    # 写只读寄存器：不改任何状态
    for a in (ref.ID, ref.B2G_OUT, ref.G2B_OUT, ref.CNT_VALUE):
        await b.write(a, rng.getrandbits(64))
        await check_all()
    # 读只写寄存器多次：读 0，不改计数器
    for _ in range(4):
        for a in (ref.CNT_CLEAR, ref.CNT_SET, ref.CNT_STEP):
            await b.read(a, expect=0)
    await check_all()
    # 未定义索引：每个已定义索引翻转任一位（共 9 x 18 个候选别名）以及若干固定索引，写随机值后读 0
    undefined = set()
    for d in ref.DEFINED:
        for k in range(18):
            a = d ^ (1 << k)
            if a not in ref.DEFINED:
                undefined.add(a)
    undefined |= {0x0, 0x1, 0x2, 0x3, 0x1F, 0x21, 0x2F, 0x34, 0x3F, 0x44, 0x7F, 0x100, 0x1FF00, 0x3FFFF}
    undefined -= set(ref.DEFINED)
    for a in sorted(undefined):
        await b.write(a, rng.getrandbits(64))
        await b.read(a, expect=0)
    await check_all()
    # 输入寄存器 64 位全宽读回
    for v in (ref.MASK64, 0x8000_0000_0000_0001, 0x0123_4567_89AB_CDEF):
        await b.write(ref.B2G_IN, v)
        await b.write(ref.G2B_IN, v ^ ref.MASK64)
        await b.read(ref.B2G_IN, expect=v)
        await b.read(ref.G2B_IN, expect=v ^ ref.MASK64)
    await b.flush()


@cocotb.test()
async def test_addr_sweep(dut):
    """地址精确译码：设好非零状态后读全部 2^18 个索引（未定义读 0），再向每个未定义索引写随机值，状态不变。"""
    rng = random.Random(ref.SEED_SIM + 3)
    b = await _bench(dut)
    await b.write(ref.B2G_IN, rng.getrandbits(64))
    await b.write(ref.G2B_IN, rng.getrandbits(64))
    await b.write(ref.CNT_SET, rng.getrandbits(32) | 0x8000_0000)
    for a in range(1 << 18):
        await b.read(a)
    for a in range(1 << 18):
        if a in ref.DEFINED:
            continue
        await b.write(a, rng.getrandbits(64))
        if a % 4096 == 4095:
            for r in (ref.B2G_IN, ref.B2G_OUT, ref.G2B_IN, ref.G2B_OUT, ref.CNT_VALUE):
                await b.read(r)
    for r in ref.DEFINED:
        await b.read(r)
    await b.flush()


@cocotb.test()
async def test_reset(dut):
    """R-7：复位清 0、复位沿的读写被忽略、复位前一拍的读的应答被丢掉、复位释放后第一沿照常工作。"""
    rng = random.Random(ref.SEED_SIM + 4)
    b = await _bench(dut)

    async def load():
        await b.write(ref.B2G_IN, rng.getrandbits(64) | 1)
        await b.write(ref.G2B_IN, rng.getrandbits(64) | 1)
        await b.write(ref.CNT_SET, rng.getrandbits(32) | 1)
        await b.read(ref.B2G_IN, expect=b.model.b2g_in)
        await b.read(ref.CNT_VALUE, expect=b.model.cnt.value())

    async def zeros():
        for a in ref.DEFINED:
            await b.read(a, expect=ref.ID_VALUE if a == ref.ID else 0)

    for n in (1, 2, 5):
        await load()
        await b.read(ref.G2B_OUT)                       # 这一读的应答拍 rst_n 已为低：必须丢掉
        await b.cycle(rst_n=0, write=(ref.B2G_IN, rng.getrandbits(64)))   # 复位沿的写被忽略
        for _ in range(n - 1):
            await b.cycle(rst_n=0, read=ref.B2G_IN)     # 复位沿的读不应答
            await b.cycle(rst_n=0, write=(ref.CNT_STEP, 0))
        await zeros()                                    # 释放后第一沿就照常应答
    # 复位释放的第一沿就写、下一拍读
    await load()
    await b.reset(2)
    await b.write(ref.CNT_STEP, 0)
    await b.read(ref.CNT_VALUE, expect=0x1)
    await b.write(ref.B2G_IN, 0x5)
    await b.read(ref.B2G_OUT, expect=0x7)
    await b.flush()


@cocotb.test()
async def test_mixed_traffic(dut):
    """混合随机流量：每拍随机读/写/空闲（空闲拍总线上放无关地址和数据），偶尔复位，逐拍对照参考模型。"""
    rng = random.Random(ref.SEED_SIM + 5)
    b = await _bench(dut)
    hot = list(ref.DEFINED) * 4 + [0x21, 0x34, 0x44, 0x10030, 0x3FFFF, 0x20030]
    for i in range(40000):
        r = rng.random()
        if r < 0.0003:
            for _ in range(rng.randint(1, 3)):
                await b.cycle(rst_n=0, read=rng.choice(hot) if rng.random() < 0.5 else None)
            continue
        a = rng.choice(hot)
        if r < 0.40:
            await b.write(a, rng.getrandbits(64) if rng.random() < 0.9 else rng.choice([0, ref.MASK64]))
        elif r < 0.85:
            await b.read(a)
        else:
            await b.idle(1, junk=(rng.choice(hot), rng.getrandbits(64)))
    await b.flush()
    assert b.responses > 15000, f"只检查了 {b.responses} 个读应答"
