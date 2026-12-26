"""enc8b10b 的需求测试（合同 v1，spec/architecture.md）。只经 softreg 端口驱动和读取。

每个读都由 softreg_bus 按寄存器级模型（enc8b10b_model，码表 ref8b10b = IEEE 802.3 第 36 条）自动比对；
各测试另外直接按 ref8b10b 逐项核对需求本身（码组、RD、标志、计数），并数清核对过的用例数。
"""

import random

import cocotb
from cocotb.clock import Clock

import ref8b10b as ref
from enc8b10b_model import (CLEAR, CNT_CERR, CNT_DERR, CNT_KERR, ID, ID_VALUE, POP, RD, RX_CODE, STATUS, TOTAL,
                            TX_BYTE, fields)
from softreg_bus import IDLE, R, SoftRegBus, W

METRICS = {}
RD_NAME = ("RD-", "RD+")


async def start(dut, strict=False):
    Clock(dut.clk, 10, unit="ns").start()
    bus = SoftRegBus(dut, strict_latency=strict)
    await bus.reset(4)
    # 复位值（spec §4）：ID、RD=0、STATUS=0、计数器 0、POP 空
    res = await bus.run([R(ID, "复位后 ID"), R(RD, "复位后 RD"), R(STATUS, "复位后 STATUS"), R(POP, "复位后 POP"),
                         R(CNT_CERR, "复位后"), R(CNT_DERR, "复位后"), R(CNT_KERR, "复位后"), R(TOTAL, "复位后")])
    got = [r[3] for r in res]
    assert got == [ID_VALUE, 0, 0, 0, 0, 0, 0, 0], f"复位后 ID/RD/STATUS/POP/CNT×3/TOTAL 读得 {[hex(g) for g in got]}"
    return bus


def drain_reads(n):
    """读 STATUS、n 次 POP、三个计数器、RD。"""
    return [R(STATUS, "批末 STATUS")] + [R(POP, f"POP #{i}") for i in range(n)] + \
        [R(CNT_CERR, "批末"), R(CNT_DERR, "批末"), R(CNT_KERR, "批末"), R(RD, "批末 RD")]


def pops(res):
    return [r[3] for r in res if r[1] == POP]


def check_entry(got, *, code, byte, k, cerr, derr, kerr, erd, drd, src, what):
    want = (1 << 31 | src << 24 | drd << 23 | erd << 22 | kerr << 21 | derr << 20 | cerr << 19 | k << 18
            | byte << 10 | code)
    assert got == want, f"{what}：条目读得 {got:#x} [{fields(got)}]，参考模型 {want:#x} [{fields(want)}]"


# ---------------------------------------------------------------------------------------------------------------
async def enc_cases(bus, cases, gap):
    """cases: [(byte, kflag, rd)]，每个用例：写 RD 把两侧设为 rd、写 TX_BYTE；gap 拍空拍；每 64 个用例读回。"""
    out = []
    for i in range(0, len(cases), 64):
        batch = cases[i:i + 64]
        ops = []
        for b, k, rd in batch:
            ops += [W(RD, 0x300 | rd | rd << 1), W(TX_BYTE, b | k << 8, f"{ref.name(b, k)} {RD_NAME[rd]}")]
            ops += [IDLE] * gap
        ops += [IDLE, IDLE]
        res = await bus.run(ops + drain_reads(len(batch)))
        out += list(zip(batch, pops(res)))
    return out


@cocotb.test()
async def test_enc_data(dut):
    """ENC_DATA：256 个数据字符 × RD-/RD+，每个用例先把两侧 RD 设好再写字节；码组、编码后 RD 与参考模型逐位相同。"""
    bus = await start(dut)
    rng = random.Random(1)
    cases = [(b, 0, rd) for b in range(256) for rd in (0, 1)]
    rng.shuffle(cases)
    n = 0
    for (b, k, rd), got in await enc_cases(bus, cases, gap=1):
        code, kerr, erd = ref.encode(b, 0, rd)
        check_entry(got, code=code, byte=b, k=0, cerr=0, derr=0, kerr=0, erd=erd, drd=erd, src=0,
                    what=f"编码 {ref.name(b, 0)}（{b:#04x}）于 {RD_NAME[rd]}（码组应为 {ref.to_str(code)}）")
        n += 1
    assert n == 512, f"只核对了 {n} 个用例，应为 512"


@cocotb.test()
async def test_enc_data__stream(dut):
    """ENC_DATA：256 个数据字符随机顺序连续编码两遍（不重设 RD），码组与 RD 链与参考模型相同。"""
    bus = await start(dut)
    rng = random.Random(2)
    seq = list(range(256)) * 2
    rng.shuffle(seq)
    rd, n = 0, 0
    await bus.run([W(RD, 0x300), W(CLEAR, 0xF)])
    for i in range(0, len(seq), 64):
        chunk = seq[i:i + 64]
        res = await bus.run([W(TX_BYTE, b) for b in chunk] + [IDLE] + drain_reads(64))
        for b, got in zip(chunk, pops(res)):
            code, _, nrd = ref.encode(b, 0, rd)
            check_entry(got, code=code, byte=b, k=0, cerr=0, derr=0, kerr=0, erd=nrd, drd=nrd, src=0,
                        what=f"连续流第 {n} 个字节 {ref.name(b, 0)}，编码前 {RD_NAME[rd]}")
            rd, n = nrd, n + 1
    assert n == 512


@cocotb.test()
async def test_enc_k(dut):
    """ENC_K：12 个合法 K × RD-/RD+ 的码组与 RD；244 个非法 K × RD-/RD+：KERR=1、K 错误计数每个加一、按数据码组编码。"""
    bus = await start(dut)
    rng = random.Random(3)
    legal = [(b, 1, rd) for b in ref.LEGAL_K for rd in (0, 1)]
    illegal = [(b, 1, rd) for b in ref.ILLEGAL_K for rd in (0, 1)]
    cases = legal + illegal
    rng.shuffle(cases)
    await bus.run([W(CLEAR, 0xF)])
    n_legal = n_illegal = 0
    kerr_total = 0
    for i in range(0, len(cases), 64):
        batch = cases[i:i + 64]
        before = (await bus.run([R(CNT_KERR, "批前 K 错误计数")]))[0][3]
        res = await enc_cases(bus, batch, gap=1)
        after = (await bus.run([R(CNT_KERR, "批后 K 错误计数")]))[0][3]
        n_bad = sum(1 for b, _, _ in batch if b not in ref.KTAB)
        assert after - before == n_bad, \
            f"第 {i // 64} 批：{n_bad} 个非法 K，K 错误计数从 {before} 到 {after}，应加 {n_bad}"
        kerr_total += n_bad
        for (b, k, rd), got in res:
            code, kerr, erd = ref.encode(b, 1, rd)
            if b in ref.KTAB:
                assert kerr == 0
                check_entry(got, code=code, byte=b, k=1, cerr=0, derr=0, kerr=0, erd=erd, drd=erd, src=0,
                            what=f"合法 {ref.name(b, 1)} 于 {RD_NAME[rd]}（码组应为 {ref.to_str(code)}）")
                n_legal += 1
            else:
                dcode = ref.encode(b, 0, rd)[0]
                assert kerr == 1 and code == dcode
                check_entry(got, code=dcode, byte=b, k=0, cerr=0, derr=0, kerr=1, erd=erd, drd=erd, src=0,
                            what=f"非法 K {b:#04x} 于 {RD_NAME[rd]}：应 KERR=1 并按 {ref.name(b, 0)} 编码 "
                                 f"{ref.to_str(dcode)}")
                n_illegal += 1
    # 单个非法 K：计数恰好加一
    res = await bus.run([R(CNT_KERR), W(TX_BYTE, 0x100 | 0x00), IDLE, IDLE, R(CNT_KERR), R(POP)])
    assert res[1][3] == res[0][3] + 1, f"单个非法 K（K 标志 + 0x00）：K 错误计数 {res[0][3]} -> {res[1][3]}，应加一"
    assert res[2][3] >> 21 & 1, f"单个非法 K：条目 KERR 应为 1，读得 [{fields(res[2][3])}]"
    assert (n_legal, n_illegal) == (24, 488), f"核对了 {n_legal} 个合法、{n_illegal} 个非法 K 用例，应为 24、488"
    assert kerr_total + 1 == (await bus.run([R(CNT_KERR)]))[0][3]


# ---------------------------------------------------------------------------------------------------------------
async def dec_cases(bus, gap):
    rng = random.Random(4 + gap)
    cases = [(c, rd) for c in range(1024) for rd in (0, 1)]
    rng.shuffle(cases)
    n = 0
    seen = set()
    for i in range(0, len(cases), 64):
        batch = cases[i:i + 64]
        ops = []
        for c, rd in batch:
            ops += [W(RD, 0x200 | rd << 1), W(RX_CODE, c, f"码组 {c:#05x}（{ref.to_str(c)}）于 {RD_NAME[rd]}")]
            ops += [IDLE] * gap
        ops += [IDLE, IDLE]
        res = await bus.run(ops + drain_reads(len(batch)))
        for (c, rd), got in zip(batch, pops(res)):
            byte, k, cerr, derr, drd = ref.decode(c, rd)
            check_entry(got, code=c, byte=byte, k=k, cerr=cerr, derr=derr, kerr=0, erd=0, drd=drd, src=1,
                        what=f"解码码组 {c:#05x}（abcdeifghj={ref.to_str(c)}）于 {RD_NAME[rd]}")
            n += 1
            seen.add((c, rd))
    assert n == 2048 and len(seen) == 2048, f"核对了 {n} 个用例（{len(seen)} 个不同），应为 2048"


@cocotb.test()
async def test_dec_all(dut):
    """DEC_ALL：1024 码组 × RD-/RD+，每个用例先写 RD（解码器一侧）再写 RX_CODE，2048 个独立用例；
    字节、K、CERR、DERR、解码后 RD 与参考模型逐位相同（用例之间空一拍）。"""
    bus = await start(dut)
    await dec_cases(bus, gap=1)


@cocotb.test()
async def test_dec_all__back_to_back(dut):
    """DEC_ALL：同样 2048 个用例，RD 写、码组写背靠背（下一用例的 RD 写与上一码组的解码同沿，spec §3 规则 4：
    条目 DRD 仍是按所用 RD 算出的值）。"""
    bus = await start(dut)
    await dec_cases(bus, gap=0)


# ---------------------------------------------------------------------------------------------------------------
def rand_code(rng):
    if rng.random() < 0.4:
        return rng.randrange(1024)
    b = rng.randrange(256)
    k = 1 if b in ref.KTAB and rng.random() < 0.5 else 0
    return ref.to_int(ref.group(b, k, rng.randrange(2)))


def rand_byte(rng, p_legal_k=0.10, p_illegal_k=0.01):
    r = rng.random()
    if r < p_legal_k:
        return rng.choice(ref.LEGAL_K) | 0x100
    if r < p_legal_k + p_illegal_k:
        return rng.choice(ref.ILLEGAL_K) | 0x100
    return rng.randrange(256)


async def counts(bus, what):
    res = await bus.run([R(CNT_CERR, what), R(CNT_DERR, what), R(CNT_KERR, what)])
    return [r[3] for r in res]


@cocotb.test()
async def test_err_count(dut):
    """ERR_COUNT：随机码组序列（含非法码组、不一致性错误）+ 夹非法 K 的字节流；三个计数与参考模型相同；
    单独清、一起清后从 0 重新计。"""
    bus = await start(dut)
    rng = random.Random(5)
    await bus.run([W(RD, 0x300), W(CLEAR, 0xF)])
    want = [0, 0, 0]
    dec_rd = 0
    # A：直接写入的随机码组序列（背靠背，RD 链由序列自己决定）
    for batch in range(24):
        codes = [rand_code(rng) for _ in range(64)]
        await bus.run([W(RX_CODE, c, f"随机码组 {c:#05x}") for c in codes] + [IDLE] + drain_reads(64))
        for c in codes:
            _, _, ce, de, dec_rd = ref.decode(c, dec_rd)
            want[0] += ce
            want[1] += de
        got = await counts(bus, f"随机码组第 {batch} 批后")
        assert got == want, f"随机码组第 {batch} 批后计数 CERR/DERR/KERR = {got}，参考模型 {want}"
    assert want[0] > 100 and want[1] > 50, f"激励自检：非法码组 {want[0]}、不一致性错误 {want[1]} 太少"
    # B：夹非法 K 的字节流（编码器 → 解码器）
    await bus.run([W(RD, 0x300)])
    enc_rd = 0
    for batch in range(16):
        bs = [rand_byte(rng, 0.10, 0.08) for _ in range(64)]
        await bus.run([W(TX_BYTE, b) for b in bs] + [IDLE] + drain_reads(64))
        for b in bs:
            _, ke, enc_rd = ref.encode(b & 0xFF, b >> 8, enc_rd)
            want[2] += ke
        got = await counts(bus, f"字节流第 {batch} 批后")
        assert got == want, f"字节流第 {batch} 批后计数 CERR/DERR/KERR = {got}，参考模型 {want}"
    assert want[2] > 40, f"激励自检：非法 K 只有 {want[2]} 个"
    # C：清零。单独清每一个、清 0 无效、只清缓冲不动计数、一起清；每次清后再计数，从 0 重计
    for mask in (0x2, 0x4, 0x8, 0x0, 0x1, 0xE, 0xF):
        await bus.run([W(CLEAR, mask), IDLE])
        for i in range(3):
            if mask >> (i + 1) & 1:
                want[i] = 0
        got = await counts(bus, f"CLEAR←{mask:#x} 之后")
        assert got == want, f"CLEAR←{mask:#x} 之后计数 CERR/DERR/KERR = {got}，应为 {want}"
        # 再来一批混合事件：码组 + 非法 K 字节
        codes = [rand_code(rng) for _ in range(32)]
        bs = [rand_byte(rng, 0.10, 0.15) for _ in range(32)]
        await bus.run([W(RD, 0x300 | dec_rd << 1 | enc_rd)] + [W(RX_CODE, c) for c in codes] +
                      [W(TX_BYTE, b) for b in bs] + [IDLE] + drain_reads(64))
        for c in codes:
            _, _, ce, de, dec_rd = ref.decode(c, dec_rd)
            want[0] += ce
            want[1] += de
        dec_rd_tx = dec_rd
        for b in bs:
            code, ke, enc_rd = ref.encode(b & 0xFF, b >> 8, enc_rd)
            want[2] += ke
            _, _, ce, de, dec_rd_tx = ref.decode(code, dec_rd_tx)
            want[0] += ce
            want[1] += de
        dec_rd = dec_rd_tx
        got = await counts(bus, f"CLEAR←{mask:#x} 后再计数")
        assert got == want, f"CLEAR←{mask:#x} 后重新计数 CERR/DERR/KERR = {got}，参考模型 {want}"


@cocotb.test()
async def test_err_count__same_edge(dut):
    """ERR_COUNT：CLEAR 与上一拍写入的码组在同一沿压入/计数（spec §3 规则 4，按位）：置位的目标清零且这次不计，
    没置位的照常压入/计数；CLEAR←0 无效。"""
    bus = await start(dut)
    bad = 0x000      # 两列都没有：非法码组
    derr_code = ref.to_int(ref.group(0x00, 0, 1))  # D0.0 的 RD+ 列，在 RD- 下解码：不一致性错误
    events = [("非法码组", [W(RD, 0x300), W(RX_CODE, bad)]),
              ("不一致性错误", [W(RD, 0x300), W(RX_CODE, derr_code)]),
              ("非法 K", [W(RD, 0x300), W(TX_BYTE, 0x100 | 0x55)])]
    n = 0
    for mask in (0x0, 0x1, 0x2, 0x4, 0x8, 0xE, 0xF, 0x3, 0x5, 0x9):
        for ename, ev in events:
            # 前提：清空，造出每个计数各 2 次事件、缓冲里留 3 项
            pre = [W(CLEAR, 0xF), W(RD, 0x300), W(RX_CODE, bad), W(RX_CODE, bad), W(RD, 0x300),
                   W(RX_CODE, derr_code), W(RD, 0x300), W(RX_CODE, derr_code), W(RD, 0x300),
                   W(TX_BYTE, 0x101), W(TX_BYTE, 0x101), IDLE, IDLE]
            res = await bus.run(pre + [R(STATUS), R(CNT_CERR), R(CNT_DERR), R(CNT_KERR)])
            base_level = res[0][3] & 0x7F
            base = [r[3] for r in res[1:]]
            assert base == [2, 2, 2] and base_level == 6, f"前提：计数 {base}、LEVEL {base_level}，应为 [2,2,2]、6"
            # 事件的码组在沿 E-1 写入，CLEAR 在沿 E
            res = await bus.run(ev + [W(CLEAR, mask, f"CLEAR←{mask:#x} 与 {ename} 同沿")] + [IDLE, IDLE] +
                                [R(STATUS, f"CLEAR←{mask:#x} 与 {ename} 同沿之后"),
                                 R(CNT_CERR, f"CLEAR←{mask:#x} 与 {ename} 同沿之后"),
                                 R(CNT_DERR, f"CLEAR←{mask:#x} 与 {ename} 同沿之后"),
                                 R(CNT_KERR, f"CLEAR←{mask:#x} 与 {ename} 同沿之后")])
            level = res[0][3] & 0x7F
            got = [r[3] for r in res[1:]]
            ev_inc = [ename == "非法码组", ename == "不一致性错误", ename == "非法 K"]
            want = [0 if mask >> (i + 1) & 1 else 2 + int(ev_inc[i]) for i in range(3)]
            want_level = 0 if mask & 1 else base_level + 1
            assert got == want and level == want_level, \
                (f"CLEAR←{mask:#x} 与 {ename} 的压入同沿：计数 CERR/DERR/KERR = {got}、LEVEL={level}，"
                 f"spec §3 规则 4 要求 {want}、LEVEL={want_level}")
            n += 1
    assert n == 30


# ---------------------------------------------------------------------------------------------------------------
async def byte_per_clk(dut, kind):
    bus = await start(dut)
    rng = random.Random(6 if kind == "tx" else 7)
    N = 64
    await bus.run([W(RD, 0x300), W(CLEAR, 0xF), IDLE])
    if kind == "tx":
        data = [rand_byte(rng, 0.10, 0.05) for _ in range(N)]
        writes = [W(TX_BYTE, b) for b in data]
    else:
        data = [rand_code(rng) for _ in range(N)]
        writes = [W(RX_CODE, c) for c in data]
    # N 次背靠背写（沿 W-63..W），沿 W+1 读 STATUS（L-1 拍），沿 W+2 读 STATUS（L 拍）
    res = await bus.run(writes + [R(STATUS, "最后一次写后 L-1=1 拍"), R(STATUS, "最后一次写后 L=2 拍")] +
                        [R(POP, f"POP #{i}") for i in range(N)] + [R(STATUS, "全部弹出后")])
    wlast = res[0][0] - 1
    assert res[0][0] == wlast + 1 and res[1][0] == wlast + 2
    lv1, lv2 = res[0][3] & 0x7F, res[1][3] & 0x7F
    assert lv1 == N - 1, f"最后一次写（第 {wlast} 拍）之后 L-1=1 拍读 STATUS：LEVEL={lv1}，应为 {N - 1}"
    assert lv2 == N, f"最后一次写（第 {wlast} 拍）之后 L=2 拍读 STATUS：LEVEL={lv2}，应为 {N}"
    assert res[1][3] >> 8 & 1 == 0, "64 项不应溢出（OVF=0）"
    got = [r[3] for r in res[2:2 + N]]
    rd_e = rd_d = 0
    for i, (x, g) in enumerate(zip(data, got)):
        if kind == "tx":
            code, kerr, rd_e2 = ref.encode(x & 0xFF, x >> 8, rd_e)
            byte, k, ce, de, rd_d = ref.decode(code, rd_d)
            check_entry(g, code=code, byte=byte, k=k, cerr=ce, derr=de, kerr=kerr, erd=rd_e2, drd=rd_d, src=0,
                        what=f"第 {i} 项（TX_BYTE {x:#05x}）")
            rd_e = rd_e2
        else:
            byte, k, ce, de, rd_d = ref.decode(x, rd_d)
            check_entry(g, code=x, byte=byte, k=k, cerr=ce, derr=de, kerr=0, erd=0, drd=rd_d, src=1,
                        what=f"第 {i} 项（RX_CODE {x:#05x}）")
    assert res[-1][3] & 0x7F == 0


@cocotb.test()
async def test_byte_per_clk(dut):
    """BYTE_PER_CLK：64 次背靠背 TX_BYTE；L-1 拍 LEVEL=63、L 拍 LEVEL=64；64 项与参考模型相同。"""
    await byte_per_clk(dut, "tx")


@cocotb.test()
async def test_byte_per_clk__rx_code(dut):
    """BYTE_PER_CLK：同上，64 次背靠背 RX_CODE（直接解码路径）。"""
    await byte_per_clk(dut, "rx")


# ---------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def test_regmap(dut):
    """不对应单条需求（spec §3/§4 的其余规则）：读延迟恰 1 拍、未定义索引读 0、只读寄存器写忽略、写 POP 不弹出、
    只写寄存器读 0、RD 各侧使能、溢出与 OVF、空时 POP 与同沿压入、POP 与满时压入同沿、TOTAL、运行中复位。"""
    bus = await start(dut, strict=True)
    rng = random.Random(8)
    # 未定义索引与全译码（18 位）
    addrs = [11, 12, 15, 16, 31, 0x100, 0x3FFFF, 0x20000, 0x20001, 0x20004, 0x10005, 0x8003, 0x40A]
    res = await bus.run([W(TX_BYTE, 0x0AA), IDLE, IDLE] + [R(a, f"索引 {a:#x}") for a in addrs])
    assert all(r[3] == 0 for r in res), "未定义索引应读 0"
    # 写只读寄存器、写 POP、未定义索引写：都不改变状态
    await bus.run([W(ID, 0x1234), W(STATUS, 0x1FF), W(POP, 1), W(POP, 1), W(CNT_CERR, 5), W(CNT_DERR, 5),
                   W(CNT_KERR, 5), W(TOTAL, 0), W(0x20001, 0x0FF), W(0x20002, 0x3FF), W(0x3FFFF, 0xF)] +
                  [R(ID), R(STATUS, "写 POP 不应弹出"), R(TOTAL), R(TX_BYTE), R(RX_CODE), R(CLEAR), R(STATUS)])
    # RD 两侧使能位
    res = await bus.run([W(RD, 0x101), R(RD), W(RD, 0x202), R(RD), W(RD, 0x003), R(RD), W(RD, 0x100), R(RD),
                         W(RD, 0x200), R(RD)])
    assert [r[3] for r in res] == [1, 3, 3, 2, 0], f"RD 写使能：读得 {[r[3] for r in res]}，应为 [1, 3, 3, 2, 0]"
    # 溢出：清空后 66 次写，65、66 项丢弃，OVF 粘滞；CLEAR[0] 清 OVF
    await bus.run([W(CLEAR, 0xF)] + [W(TX_BYTE, rand_byte(rng)) for _ in range(66)] + [IDLE, IDLE] +
                  [R(STATUS, "66 次写后")] + [R(POP) for _ in range(10)] + [R(STATUS, "弹出 10 项后 OVF 仍为 1")])
    await bus.run([W(CLEAR, 0x1), R(STATUS, "CLEAR[0] 后")])
    # 满时同沿 POP 与压入：压入丢弃（看沿前 LEVEL）
    await bus.run([W(CLEAR, 0xF)] + [W(RX_CODE, rand_code(rng)) for _ in range(64)] + [IDLE] +
                  [W(RX_CODE, 0x0B9), R(POP, "满时 POP 与压入同沿"), R(STATUS), R(POP), R(STATUS)])
    await bus.run([W(CLEAR, 0x1)])
    # 空时 POP 与压入同沿：POP 读 0，压入留下
    await bus.run([W(RX_CODE, 0x0B9), R(POP, "空时同沿 POP 读 0"), R(STATUS, "压入的项应留下"), R(POP), R(STATUS)])
    # 背靠背读与随机流量
    ops = []
    for _ in range(3000):
        r = rng.random()
        if r < 0.3:
            ops.append(W(TX_BYTE, rand_byte(rng)))
        elif r < 0.5:
            ops.append(W(RX_CODE, rand_code(rng)))
        elif r < 0.55:
            ops.append(W(RD, rng.randrange(0x400)))
        elif r < 0.58:
            ops.append(W(CLEAR, rng.randrange(16)))
        elif r < 0.85:
            ops.append(R(POP))
        elif r < 0.95:
            ops.append(R(rng.choice([STATUS, RD, CNT_CERR, CNT_DERR, CNT_KERR, TOTAL])))
        else:
            ops.append(IDLE)
    await bus.run(ops)
    # 运行中复位：之后一切回到复位值
    await bus.run([W(RD, 0x303), W(RX_CODE, 0), W(TX_BYTE, 0x1BC), W(RX_CODE, 0)], drain=False)
    await bus.reset(2)  # 复位沿上级间寄存器里还有一个码组、计数器非 0、缓冲非空
    res = await bus.run([R(RD), R(STATUS), R(CNT_CERR), R(CNT_DERR), R(CNT_KERR), R(TOTAL), R(POP)])
    assert [r[3] for r in res] == [0] * 7, f"运行中复位后 RD/STATUS/CNT×3/TOTAL/POP 读得 {[r[3] for r in res]}"
    res = await bus.run([W(TX_BYTE, 0x0), IDLE, IDLE, R(TOTAL), R(POP)])
    assert res[0][3] == 1 and res[1][3] & 0x3FF == 0x0B9, "复位后第一个字节 D0.0 应在 RD- 下编为 0x0B9，TOTAL=1"
