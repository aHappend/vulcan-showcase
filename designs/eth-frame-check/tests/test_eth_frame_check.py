"""eth_frame_check 的 cocotb 测试：FUNC、BOUNDARY、CLEAR、REGMAP。

全部经端口驱动和观察（不读内部信号）。期望值来自 tests/eth_ref.py（独立 Python 参考模型，zlib.crc32），
总线时序按 spec/architecture.md 第 3 节的 R-1..R-6，由 tests/eth_bench.py 逐沿检查。
"""
import random
import zlib
from collections import Counter

import cocotb

from eth_bench import Bench, TestError
from eth_ref import (ID_VALUE, REG_ID, REG_DATA, REG_END, REG_CTRL, REG_GOOD, REG_FCS_ERR, REG_RUNT,
                     REG_OVERSIZE, REG_LAST, REG_STATUS, CLS_GOOD, CLS_FCS, CLS_RUNT, CLS_OVER, CLS_NAMES,
                     classify, last_word, status_word, random_frame, encode, build_frame, boundary_frames,
                     M64)

TOP = "eth_frame_check"
METRICS = {}

N_FUNC = 10000
COUNTERS = (REG_GOOD, REG_FCS_ERR, REG_RUNT, REG_OVERSIZE)


async def _start(dut, rng=None, n=6):
    b = Bench(dut)
    await b.start()
    await b.reset(n, rng)
    return b


def _frame(rng, cls, L=None, vlan=False, addr="ucast"):
    """一个给定分类的帧（定向测试用）。"""
    if cls == CLS_GOOD:
        f = build_frame(rng, L or 100, vlan, addr, True)
    elif cls == CLS_FCS:
        f = build_frame(rng, L or 100, vlan, addr, False)
    elif cls == CLS_RUNT:
        f = build_frame(rng, L or 30, vlan, addr, True)
    else:
        f = build_frame(rng, L or 1600, vlan, addr, True)
    assert classify(f)["cls"] == cls, (cls, L, vlan)
    return f


async def _frame_and_check(b, f, extra=0):
    await b.send(encode(f))
    await b.check_frame(extra)


async def _read_all(b, regs, want):
    """背靠背读 regs，每个和字面期望 want[i] 比较（同时和参考模型比较）。"""
    hs = []
    for a, w in zip(regs, want):
        hs.append(await b.rd(a, literal=w))
    return hs


async def _wait8(b):
    """等到最近一次写之后的第 8 个沿（R-5）。"""
    n = b.last_wr + 8 - b.e
    if n > 0:
        await b.idle(n)


# ======================================================================== FUNC
@cocotb.test()
async def test_func(dut):
    """≥10,000 个随机帧（合同假设的分布），每帧之后读四个计数、LAST、STATUS 与参考模型逐位比较。"""
    rng = random.Random(0xE7F0C)
    b = await _start(dut)
    st = Counter()
    for i in range(N_FUNC):
        f, meta = random_frame(rng)
        info = classify(f)
        b.ctx = (f"随机帧 #{i} L={info['L']} vlan={int(info['vlan'])} 广播={int(info['bcast'])} "
                 f"组播={int(info['mcast'])} FCS正确={int(info['fcs_ok'])} 分类={CLS_NAMES[info['cls']]}")
        st["cls_" + str(info["cls"])] += 1
        st["vlan"] += info["vlan"]
        st["bcast"] += info["bcast"]
        st["mcast"] += info["mcast"]
        st["corrupted"] += meta["corrupted"]
        st["ucast"] += int(info["L"] >= 6 and not info["bcast"] and not info["mcast"])
        writes = encode(f, rng, variants=True)
        gap_p = 0.05 if rng.random() < 0.10 else 0.0
        mid = None
        if len(writes) > 4 and rng.random() < 0.03:
            # 帧中间停 8 拍，读 STATUS 和 LAST（spec 第 6 节：帧中间可以读）
            k = rng.randrange(1, len(writes) - 1)

            async def _mid():
                await _wait8(b)
                await b.rd(REG_STATUS, must=True)
                await b.rd(REG_LAST, must=True)
                st["mid_reads"] += 1
            mid = (k, _mid)
        await b.send(writes, rng, gap_p, mid)
        await b.check_frame(extra=rng.choice([0] * 8 + [1, 3, 9]))
    await b.flush()
    n = b.count_frames()
    assert n == N_FUNC, f"逐位比较过的帧 {n}，应为 {N_FUNC}（有帧的读没有应答或没有比较）"
    METRICS["frames_checked"] = n
    METRICS["frames_runt"] = st["cls_2"]
    METRICS["frames_oversize"] = st["cls_3"]
    METRICS["frames_fcs_err"] = st["cls_1"]
    METRICS["frames_good"] = st["cls_0"]
    METRICS["frames_vlan"] = st["vlan"]
    METRICS["frames_broadcast"] = st["bcast"]
    METRICS["frames_multicast"] = st["mcast"]
    METRICS["frames_unicast"] = st["ucast"]
    METRICS["frames_fcs_corrupted"] = st["corrupted"]
    METRICS["frames_mid_status_reads"] = st["mid_reads"]
    METRICS["read_latency_max"] = b.lat_max
    dut._log.info(f"test_func: {n} 帧逐位一致；分类 {dict(st)}；读 {b.n_reads} 次，"
                  f"延迟 {b.lat_min}..{b.lat_max}，{b.e} 拍")


# ======================================================================== BOUNDARY
@cocotb.test()
async def test_boundary(dut):
    """边界长度逐值扫描（420 帧）+ FCS 每个字节改坏 + 长度饱和（> 65535 字节）。"""
    rng = random.Random(0xB0DA)
    b = await _start(dut)
    frames, n_sweep = boundary_frames(rng)
    assert n_sweep >= 420
    for name, f in frames:
        info = classify(f)
        b.ctx = f"{name} -> 分类={CLS_NAMES[info['cls']]}"
        await b.send(encode(f, rng, variants=(rng.random() < 0.3)))
        await b.check_frame()
    # 长度饱和：L = 65534..65537 和 70001（都是过长，LAST 长度饱和于 65535），以及 STATUS 字节数饱和
    for L in (65534, 65535, 65536, 65537, 70001):
        f = build_frame(rng, L, L % 2 == 1, "bcast", True)
        info = classify(f)
        assert info["cls"] == CLS_OVER and last_word(info) & 0xFFFF == min(L, 65535)
        b.ctx = f"长度饱和 L={L}"
        w = encode(f)
        q = len(w) - 1
        if L == 70001:
            # 写到 65528 字节和 65536 字节时各停 8 拍读 STATUS
            await b.send(w[:8191])
            await _wait8(b)
            await b.rd(REG_STATUS, literal=status_word(65528))
            await b.send(w[8191:8192])
            await _wait8(b)
            await b.rd(REG_STATUS, literal=(1 | (0xFFFF << 16)))
            await b.send(w[8192:])
        else:
            await b.send(w)
        await b.check_frame()
        frames.append((b.ctx, f))
    await b.flush()
    n = b.count_frames()
    assert n == len(frames), f"逐位比较过的帧 {n}，应为 {len(frames)}"
    METRICS["frames_checked"] = n
    METRICS["frames_sweep"] = n_sweep
    METRICS["frames_fcs_byte"] = len(frames) - n_sweep - 5
    METRICS["frames_saturation"] = 5
    dut._log.info(f"test_boundary: {n} 帧逐位一致（扫描 {n_sweep}），{b.e} 拍")


# ======================================================================== CLEAR
@cocotb.test()
async def test_clear(dut):
    """CTRL 清零：清后读 0、从 0 重新计数、帧中间清零不影响该帧、END/CTRL 背靠背按写入先后排序。"""
    rng = random.Random(0xC1EA)
    b = await _start(dut)

    def counts(g, f, r, o):
        return [g, f, r, o]

    async def check_counts(want, last=None, status=0):
        await _wait8(b)
        hs = await _read_all(b, COUNTERS, want)
        if last is not None:
            hs.append(await b.rd(REG_LAST, literal=last))
        hs.append(await b.rd(REG_STATUS, literal=status))
        await b.wait_reads(hs)

    # 1. 计数各不相同：好 4、FCS 错 3、过短 2、过长 1
    seq = [CLS_GOOD, CLS_FCS, CLS_GOOD, CLS_RUNT, CLS_OVER, CLS_FCS, CLS_GOOD, CLS_RUNT, CLS_FCS, CLS_GOOD]
    for k, c in enumerate(seq):
        f = _frame(rng, c, L=[100, 120, 30, 1600][c] + k)
        b.ctx = f"清零前的帧 #{k} 分类={CLS_NAMES[c]}"
        await _frame_and_check(b, f)
    lw = last_word(classify(f))
    b.ctx = "清零前"
    await check_counts(counts(4, 3, 2, 1), lw)

    # 2. CTRL=1，第 8 拍起读：四个计数都是 0，LAST 不被清（bit31 仍为 1）
    b.ctx = "CTRL=1 之后第 8 拍"
    await b.wr(REG_CTRL, 1)
    await check_counts(counts(0, 0, 0, 0), lw)

    # 3. 从 0 重新计数
    for k, c in enumerate([CLS_GOOD, CLS_OVER, CLS_GOOD, CLS_RUNT, CLS_FCS]):
        f = _frame(rng, c, L=[200, 220, 25, 1700][c] + k)
        b.ctx = f"清零后的帧 #{k} 分类={CLS_NAMES[c]}"
        await _frame_and_check(b, f)
    lw = last_word(classify(f))
    b.ctx = "清零后重新计数"
    await check_counts(counts(2, 1, 1, 1), lw)

    # 4. bit0=0 的 CTRL 什么也不做；bit0=1 时其他位忽略
    for v in (0, 0xFFFFFFFFFFFFFFFE, 0x2, 0x8000000000000000):
        b.ctx = f"CTRL={v:#x}（bit0=0，无效）"
        await b.wr(REG_CTRL, v)
        await check_counts(counts(2, 1, 1, 1), lw)
    b.ctx = "CTRL=0xffffffffffffffff（bit0=1）"
    await b.wr(REG_CTRL, M64)
    await check_counts(counts(0, 0, 0, 0), lw)

    # 5. 帧中间清零：该帧的字节、长度、CRC 照常累积，END 时计入清零之后的计数
    for pos_name, L, c in (("第 10 个 DATA 之后", 200, CLS_GOOD), ("第 1 个 DATA 之后", 1530, CLS_OVER),
                           ("END 之前一拍（CTRL→END 相邻）", 77, CLS_FCS), ("帧的第一个写之前", 64, CLS_GOOD),
                           ("帧中间，前后都相邻", 1518, CLS_GOOD)):
        for c2 in (CLS_FCS, CLS_RUNT, CLS_OVER):        # 先让计数非 0
            await _frame_and_check(b, _frame(rng, c2, L=[0, 99, 40, 1555][c2]))
        f = _frame(rng, c, L=L)
        w = encode(f)
        k = {"第 10 个 DATA 之后": 10, "第 1 个 DATA 之后": 1, "END 之前一拍（CTRL→END 相邻）": len(w) - 1,
             "帧的第一个写之前": 0, "帧中间，前后都相邻": len(w) // 2}[pos_name]
        b.ctx = f"帧中间清零：CTRL 在{pos_name}，帧 L={L} 分类={CLS_NAMES[c]}"
        await b.send(w[:k])
        if pos_name == "第 10 个 DATA 之后":
            # 清零之后停 8 拍：STATUS 的字节数不受影响
            await b.wr(REG_CTRL, 1)
            await _wait8(b)
            await b.rd(REG_STATUS, literal=status_word(8 * k))
            await b.rd(REG_GOOD, literal=0)
        else:
            await b.wr(REG_CTRL, 1)
        await b.send(w[k:])
        want = [0, 0, 0, 0]
        want[c] = 1
        await check_counts(want, last_word(classify(f)))

    # 6. END→CTRL：CTRL 在 END 之后 g 拍（g=1 即相邻周期）：这一帧算在清零之前，清零后四个都读 0，LAST 是这一帧
    for g in (1, 2, 3, 5, 7, 8):
        for c2 in (CLS_GOOD, CLS_RUNT):
            await _frame_and_check(b, _frame(rng, c2, L=[150, 0, 50][c2] + g))
        c = [CLS_GOOD, CLS_FCS, CLS_RUNT, CLS_OVER][g % 4]
        f = _frame(rng, c, L=[300, 310, 33, 1525][c] + g)
        b.ctx = f"END→CTRL 间隔 {g} 拍，帧分类={CLS_NAMES[c]}"
        await b.send(encode(f))
        if g > 1:
            await b.idle(g - 1)
        await b.wr(REG_CTRL, 1)
        await check_counts([0, 0, 0, 0], last_word(classify(f)))

    # 7. CTRL→END：CTRL 在 END 之前 g 拍（g=1 相邻）：这一帧计入清零之后的计数（对应计数 1，其他 0）
    for g in (1, 2, 4, 7, 8):
        for c2 in (CLS_GOOD, CLS_FCS, CLS_OVER):
            await _frame_and_check(b, _frame(rng, c2, L=[160, 170, 0, 1600][c2] + g))
        c = [CLS_GOOD, CLS_FCS, CLS_RUNT, CLS_OVER][(g + 1) % 4]
        f = _frame(rng, c, L=[400, 410, 44, 1535][c] + g)
        w = encode(f)
        b.ctx = f"CTRL→END 间隔 {g} 拍，帧分类={CLS_NAMES[c]}"
        await b.send(w[:-1])
        await b.wr(REG_CTRL, 1)
        if g > 1:
            await b.idle(g - 1)
        await b.wr(*w[-1])
        want = [0, 0, 0, 0]
        want[c] = 1
        await check_counts(want, last_word(classify(f)))

    # 8. END(A)→CTRL→END(B) 每拍一次：A 在清零之前，B 在之后；CTRL→END→CTRL：全 0
    await _frame_and_check(b, _frame(rng, CLS_GOOD, L=90))
    fa = _frame(rng, CLS_OVER, L=1601)
    fb = bytes(rng.randbytes(7))                  # 只用一次 END（n=7）写的 7 字节帧：过短
    b.ctx = "END(A 过长)→CTRL→END(B 过短 L=7) 相邻"
    await b.send(encode(fa))
    await b.wr(REG_CTRL, 1)
    await b.send(encode(fb))
    await check_counts([0, 0, 1, 0], last_word(classify(fb)))
    fc = _frame(rng, CLS_GOOD, L=81)
    b.ctx = "CTRL→END(C 好帧)→CTRL 相邻"
    w = encode(fc)
    await b.send(w[:-1])
    await b.wr(REG_CTRL, 1)
    await b.wr(*w[-1])
    await b.wr(REG_CTRL, 1)
    await check_counts([0, 0, 0, 0], last_word(classify(fc)))
    # 9. 连续几个 CTRL 夹着帧的写：CTRL,CTRL,DATA..,CTRL,DATA..,END → 计 1
    fd = _frame(rng, CLS_FCS, L=129)
    w = encode(fd)
    b.ctx = "多个 CTRL 夹在帧里"
    await b.wr(REG_CTRL, 1)
    await b.wr(REG_CTRL, 3)
    await b.send(w[:5])
    await b.wr(REG_CTRL, 1)
    await b.send(w[5:])
    await check_counts([0, 1, 0, 0], last_word(classify(fd)))
    # 10. 计数越过 2^16 之后清零：65,540 个只有 END 的帧（L=0，过短），每拍一个，RUNT 读 65540（第 16 位为 1），
    #     清零后四个都读 0（清零作用于计数的全部位）；然后再从 0 计数
    n_big = 65540
    b.ctx = f"{n_big} 个 L=0 的帧每拍一个"
    for _ in range(n_big):
        await b.wr(REG_END, 0)
    l0 = last_word(classify(b""))
    await check_counts([0, 1, n_big, 0], l0)
    b.ctx = f"RUNT={n_big} 之后 CTRL=1"
    await b.wr(REG_CTRL, 1)
    await check_counts([0, 0, 0, 0], l0)
    await b.wr(REG_END, 0)
    await check_counts([0, 0, 1, 0], l0)
    await b.flush()
    METRICS["read_latency_max"] = b.lat_max
    dut._log.info(f"test_clear: 读 {b.n_reads} 次（未比较 {b.n_unchecked}），{b.e} 拍")


# ======================================================================== REGMAP
@cocotb.test()
async def test_regmap(dut):
    """寄存器表：复位值、ID、未定义地址读 0、写只读/未定义地址无效、只写寄存器读 0、rvalid 4 拍内恰好一拍、
    连续读、DATA/END 相邻连写、END 的 n 字段和忽略位、复位中途的读不应答。"""
    rng = random.Random(0x4E6A)
    b = Bench(dut)
    await b.start()
    # 1. 初始复位期间总线上有随机读写（都必须忽略，读不应答）
    await b.reset(12, rng)
    # 2. 复位值：释放之后立刻背靠背读 0..9
    b.ctx = "复位值"
    reset_vals = [ID_VALUE, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    await _read_all(b, range(10), reset_vals)
    await _read_all(b, [10, 0x3FFFF, 0x2000A, 0x20000], [0, 0, 0, 0])

    # 3. 让每个只读寄存器都不是 0：好 1、FCS 错 2、过短 3、过长 4，再留一帧进行中（24 字节）
    k = 0
    for c, n in ((CLS_GOOD, 1), (CLS_FCS, 2), (CLS_RUNT, 3), (CLS_OVER, 4)):
        for _ in range(n):
            k += 1
            await b.send(encode(_frame(rng, c, L=[100, 110, 20, 1600][c] + k, addr="mcast")))
    flast = _frame(rng, CLS_GOOD, L=1522, vlan=True, addr="bcast")
    await b.send(encode(flast))
    lw = last_word(classify(flast))
    cur = build_frame(rng, 200, False, "ucast", True)
    wcur = encode(cur)
    await b.send(wcur[:3])
    vals = [ID_VALUE, 0, 0, 0, 2, 2, 3, 4, lw, status_word(24)]
    await _wait8(b)
    b.ctx = "所有只读寄存器非 0、帧进行中 24 字节"
    hs = await _read_all(b, list(range(10)) * 2, vals * 2)     # 20 次每拍连续读（只写寄存器 DATA/END/CTRL 读 0）

    # 4. 未定义地址读 0（含只用低位或忽略高位译码时会落到真寄存器的别名）
    undef = list(range(10, 64)) + [0x3FFFF, 0x2000A, 0x3FFF8, 0x1FF00, 0x1FF04, 0x1FF08, 0x1FFFF]
    for base in (0x20000, 0x10000, 0x08000, 0x00010, 0x00020, 0x00040, 0x00080, 0x00100, 0x01000):
        undef += [base | j for j in (0, 4, 5, 6, 7, 8, 9)]
    for bit in range(4, 18):
        undef += [(1 << bit) | 4, (1 << bit) | 8, (1 << bit) | 9]
    while len(undef) < 700:
        a = rng.getrandbits(18)
        if a >= 10:
            undef.append(a)
    undef = list(dict.fromkeys(undef))
    b.ctx = "未定义地址读 0"
    for a in undef:
        await b.rd(a, literal=0)
    # 隔一拍读一次
    for a in undef[:64]:
        await b.rd(a, literal=0)
        await b.idle(1)

    # 5. 写只读寄存器无效（ID、计数、LAST、STATUS），写未定义地址无效（含 DATA/END/CTRL 的别名）
    b.ctx = "写只读寄存器"
    for a in (REG_ID, REG_GOOD, REG_FCS_ERR, REG_RUNT, REG_OVERSIZE, REG_LAST, REG_STATUS):
        for d in (0, M64, rng.getrandbits(64), 1):
            await b.wr(a, d)
    await _wait8(b)
    await _read_all(b, range(10), vals)
    b.ctx = "写未定义地址"
    walias = []
    for base in (0x20000, 0x10000, 0x00010, 0x00100, 0x3FFF0):
        walias += [(base | 1, rng.getrandbits(64)), (base | 2, (3 << 56) | 0xABCDEF), (base | 3, 1),
                   (base | 2, 0)]
    walias += [(0x3FFFF, M64), (0x2000A, 1), (10, 1), (11, M64)]
    for _ in range(200):
        a = rng.getrandbits(18)
        if a >= 10:
            walias.append((a, rng.choice([1, M64, rng.getrandbits(64), 7 << 56])))
    for a, d in walias:
        await b.wr(a, d)
    await _wait8(b)
    await _read_all(b, range(10), vals)

    # 6. 进行中的帧照常写完（前面的写没有往里加字节）
    b.ctx = "进行中的帧写完"
    await b.send(wcur[3:])
    vals[4] += 1
    vals[8] = last_word(classify(cur))
    vals[9] = 0
    await _wait8(b)
    await _read_all(b, range(10), vals)

    # 7. DATA/END 相邻连写：每拍一个写，END→DATA、END→END、DATA→END 都相邻，中间不读
    def mk_good(L, addr="ucast"):
        return build_frame(rng, L, False, addr, True)
    fA = mk_good(68)                                  # 8 DATA + END(n=4)：好帧
    fB = b""                                          # 只有 END（n=0）：L=0 过短
    fC = bytes(rng.randbytes(7))                      # 只有 END（n=7）：L=7 过短
    fD = mk_good(72, "bcast")                         # 9 DATA + END(n=0)
    fE = build_frame(rng, 1523, False, "mcast", True)  # 过长
    fF = build_frame(rng, 64, False, "ucast", False)  # FCS 错
    fG = build_frame(rng, 1522, True, "mcast", True)  # 带标签的最长好帧
    burst = []
    for f in (fA, fB, fC, fD, fE, fF, fG):
        burst += encode(f)
    b.ctx = "DATA/END 每拍连写 7 帧"
    await b.send(burst)
    for f in (fA, fB, fC, fD, fE, fF, fG):
        vals[4 + classify(f)["cls"]] += 1
    vals[8] = last_word(classify(fG))
    await _wait8(b)
    await _read_all(b, range(10), vals)

    # 8. END 的 n 字段 > 7 按 7；忽略位上的垃圾不影响
    for L, nf, garbage in ((71, 0xF, True), (79, 0x8, False), (66, 2, True), (64, 0, True), (1517, 5, True)):
        f = mk_good(L)
        w = encode(f)
        a, d = w[-1]
        n = L % 8
        d = (d & ((1 << (8 * n)) - 1)) | (nf << 56)
        if garbage:
            d |= rng.getrandbits(64) & ((((1 << 56) - 1) & ~((1 << (8 * n)) - 1)) | (0xF << 60))
        w[-1] = (a, d)
        b.ctx = f"END n 字段={nf:#x}，L={L}，忽略位{'有' if garbage else '无'}垃圾"
        await b.send(w)
        vals[4] += 1
        vals[8] = last_word(classify(f))
        await _wait8(b)
        await _read_all(b, [REG_GOOD, REG_LAST, REG_STATUS], [vals[4], vals[8], 0])

    # 9. 连续读：64 次每拍一读，交替不同寄存器和未定义地址；随后读写交错
    b.ctx = "连续读 64 次"
    pat = [REG_ID, REG_LAST, REG_GOOD, 0x2000A, REG_RUNT, REG_DATA, REG_OVERSIZE, REG_STATUS]
    await _read_all(b, pat * 8, [vals[a] if a < 10 else 0 for a in pat] * 8)
    # 空闲拍上放垃圾地址和数据（读写选通为 0）：不得有任何作用
    b.idle_rng = rng
    await b.idle(50)
    b.idle_rng = None
    await _read_all(b, range(10), vals)

    # 10. 复位中途：计数非 0、帧进行中，复位前 3 拍发读（可应答也可丢弃），复位 1 拍，复位期间的读不应答
    cur2 = build_frame(rng, 300, False, "ucast", True)
    w2 = encode(cur2)
    await b.send(w2[:5])
    await _wait8(b)
    b.ctx = "复位前"
    await b.rd(REG_GOOD)
    await b.rd(REG_STATUS)
    await b.rd(REG_ID)
    await b.reset(1)                       # 只有 1 个沿的复位
    b.ctx = "1 拍复位之后"
    await _read_all(b, range(10), reset_vals)
    await b.send(w2[:5])
    await b.reset(6, rng)                  # 复位期间随机读写
    b.ctx = "6 拍复位（期间随机读写）之后"
    await _read_all(b, range(10), reset_vals)
    # 复位前进行中的帧被丢掉：复位后从头写一个帧，长度和 CRC 只含新写的字节
    fN = build_frame(rng, 1000, True, "bcast", True)
    b.ctx = "复位之后的第一帧"
    await b.send(encode(fN))
    await _wait8(b)
    await _read_all(b, range(10), [ID_VALUE, 0, 0, 0, 1, 0, 0, 0, last_word(classify(fN)), 0])

    # 11. 复位之前刚写的 END（复位沿之前 g 拍，g=1..7）：复位之后不得计入（R-4：复位沿起回到复位值，
    #     还在流水线里的帧也丢弃）；复位释放后马上读一遍，再过 8 拍读一遍
    #     复位长 1 个沿和 2 个沿各做一遍（1 个沿时，复位之后的第一个沿就是正常沿）
    for n_rst, g in [(n, g) for n in (1, 2) for g in range(1, 8)]:
        await _wait8(b)
        await b.send(encode(_frame(rng, CLS_GOOD, L=100 + g)))   # 先让计数和 LAST 非 0
        c = [CLS_GOOD, CLS_FCS, CLS_RUNT, CLS_OVER][(g + n_rst) % 4]
        f = _frame(rng, c, L=[120, 130, 20, 1600][c] + g, addr="bcast")
        b.ctx = f"END 在复位沿之前 {g} 拍，复位 {n_rst} 拍（帧分类={CLS_NAMES[c]}）"
        await b.send(encode(f))
        if g > 1:
            await b.idle(g - 1)
        await b.reset(n_rst)
        await _read_all(b, range(10), reset_vals)
        await b.idle(8)
        await _read_all(b, range(10), reset_vals)
    # 12. 复位最后一个沿（rst_n=0）上采到的 DATA / END / CTRL：被忽略；之后的帧只含自己的字节
    for name, a, d in (("DATA", REG_DATA, rng.getrandbits(64)), ("END n=7", REG_END, (7 << 56) | rng.getrandbits(56)),
                       ("END n=0", REG_END, 0), ("CTRL", REG_CTRL, 1)):
        await b.send(encode(_frame(rng, CLS_FCS, L=99)))
        await b.send(encode(build_frame(rng, 40, False, "ucast", True))[:3])   # 帧进行中
        b.ctx = f"复位最后一拍写 {name}"
        await b.step(rst_n=0)
        await b.step(rst_n=0, wr=REG_DATA, wdata=rng.getrandbits(64))
        await b.step(rst_n=0, wr=a, wdata=d)
        await b.step()                       # 释放沿
        await _read_all(b, range(10), reset_vals)
        await b.idle(8)
        await _read_all(b, range(10), reset_vals)
        f = build_frame(rng, 64, False, "mcast", True)
        b.ctx = f"复位最后一拍写 {name} 之后的第一帧（L=64 好帧）"
        await b.send(encode(f))
        await _wait8(b)
        await _read_all(b, range(10), [ID_VALUE, 0, 0, 0, 1, 0, 0, 0, last_word(classify(f)), 0])
        await b.reset(2)
    await b.flush()
    assert b.n_rst_reads >= 1, "测试自身错误：复位期间应当发出过读"
    METRICS["read_latency_max"] = b.lat_max
    METRICS["read_latency_min"] = b.lat_min
    METRICS["reads"] = b.n_reads
    dut._log.info(f"test_regmap: 读 {b.n_reads} 次（应答 {b.n_answered}，复位丢弃 {b.n_dropped}，未比较 "
                  f"{b.n_unchecked}），延迟 {b.lat_min}..{b.lat_max}，{b.e} 拍")
