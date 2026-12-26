"""idct8x8_host 经寄存器总线的测试（只经端口）：SPECIAL、SAT、STREAM、FUNC_ANY，以及 spec 的寄存器图 / 时序
（test_spec_regmap，不对应合同条目）和 R-7 复位（test_spec_reset，不对应合同条目）。

每块的 16 个 RES 字都与 spec §3 的逐位模型比（上板要求逐位相等），合同的检查（与双精度 IDCT 取整饱和后相差 ≤ 1、
饱和值）另外单独判定。总线主机见 host_bus.py：每次读等到应答再发下一个访问，多余的 reg_rvalid、1023 沿无应答都判失败。
"""

from __future__ import annotations

import random

import cocotb

import idct_model as M
from host_bus import Host, first_diff
from ref_idct import C, Rand, block, clip, idct, reference

TOP = "idct8x8_host"
METRICS = {}

MASK64 = (1 << 64) - 1


def judge(tag, F, words, ref=None, bound=1):
    """返回问题列表：与 §3 模型的第一个不同；与双精度参考相差超过 bound 的第一个像素。"""
    probs = []
    want = M.res_words(M.model(F))
    if words != want:
        k, g, w = first_diff(words, want)
        probs.append(f"{tag}: f[{k // 8}][{k % 8}] 读到 {g}，§3 模型 {w}（RES{k // 4} 读到 {words[k // 4]:#018x}，"
                     f"期望 {want[k // 4]:#018x}）")
    ref = ref if ref is not None else reference(F)
    got = M.unpack_res(words)
    for y in range(8):
        for x in range(8):
            if abs(got[y][x] - ref[y][x]) > bound:
                probs.append(f"{tag}: f[{y}][{x}] = {got[y][x]}，双精度 IDCT 取整饱和 {ref[y][x]}，差超过 {bound}")
                return probs
    return probs


async def run_block(h, F, hi4=None, wgap=0, rgap=0):
    await h.write_block(M.coef_words(F, hi4), gap=wgap)
    words, lats = await h.read_block(gap=rgap)
    return words, lats


# ------------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def test_special(dut):
    """13 个特殊块（全 0；(0,0) 或 (7,7) 单独取 -2048、-1024、-1、1、1023、2047），全 0 块在复位后和一个非零块之后
    各跑一次：每个输出与双精度 IDCT 取整饱和后相差 ≤ 1，全 0 块输出全 0，并与 §3 模型逐位相同。"""
    h = Host(dut)
    await h.start()
    sp = M.special_blocks()
    seq = sp + [sp[0]]          # 最后的全 0 块跟在 hf_p2047 之后
    probs = []
    worst = {}
    for name, F in seq:
        words, _ = await run_block(h, F)
        ref = reference(F)
        got = M.unpack_res(words)
        worst[name] = max(abs(got[y][x] - ref[y][x]) for y in range(8) for x in range(8))
        probs += judge(f"特殊块 {name}", F, words, ref)
        if name == "zero" and words != [0] * 16:
            probs.append(f"全 0 系数块的结果不是全 0：RES = {[hex(w) for w in words]}")
    cnt, _ = await h.read(M.BLOCK_COUNT)
    assert cnt == len(seq), f"BLOCK_COUNT 读到 {cnt}，应为 {len(seq)}"
    dut._log.info(f"特殊块峰值误差 {worst}")
    assert not probs, "；".join(probs[:6])
    METRICS["special_peak_max"] = max(worst.values())


# ------------------------------------------------------------------------------------------------------------------
def sat_blocks(rng):
    """SAT 的块：多个系数非零，精确 IDCT 值在阈值外附近 (256, 262] / [-263, -257) 的像素多，另有大幅饱和的块。
    (kind, F)。"""
    out = []
    # 1) 阈值附近：先随机 2..5 个交流系数，再选直流使某个像素的精确值落在目标上
    while len(out) < 300:
        sgn = 1 if len(out) % 2 == 0 else -1
        F = [[0] * 8 for _ in range(8)]
        for _ in range(rng.randint(2, 5)):
            v, u = rng.randrange(8), rng.randrange(8)
            if (v, u) != (0, 0):
                F[v][u] = rng.randint(-300, 300)
        e = idct(F)
        if sgn > 0:
            m = max(max(r) for r in e)
            target = rng.uniform(256.05, 262.0)
        else:
            m = min(min(r) for r in e)
            target = rng.uniform(-263.0, -257.05)
        dc = round((target - m) * 8)
        if not -2048 <= dc <= 2047:
            continue
        F[0][0] = dc
        out.append(("near", F))
    # 2) 一个块里同时有 > 256 和 < -257：低频交流系数大，加小的随机系数
    for _ in range(100):
        F = [[0] * 8 for _ in range(8)]
        v, u = rng.choice(((0, 1), (1, 0), (1, 1), (0, 2), (2, 0), (2, 1), (1, 2)))
        F[v][u] = rng.choice((-1, 1)) * rng.randint(1500, 2047)
        F[0][0] = rng.randint(-800, 800)
        for _ in range(rng.randint(1, 6)):
            F[rng.randrange(8)][rng.randrange(8)] += rng.randint(-100, 100)
        out.append(("both", [[clip(x, -2048, 2047) for x in r] for r in F]))
    # 3) 12 位全范围随机块（大部分像素饱和）
    for _ in range(100):
        out.append(("full", [[rng.randint(-2048, 2047) for _ in range(8)] for _ in range(8)]))
    return out


@cocotb.test()
async def test_sat(dut):
    """多个系数非零的块：精确 IDCT 值 > 256 的像素输出正好 255，< -257 的正好 -256，任何输出都在 -256..255；
    每块也与 §3 模型逐位相同。覆盖保证：阈值外附近 (256,262] 和 [-263,-257) 的像素各至少 120 个。"""
    h = Host(dut)
    await h.start()
    rng = random.Random(0x5A7)
    probs = []
    n_hi = n_lo = n_hi_near = n_lo_near = 0
    for j, (kind, F) in enumerate(sat_blocks(rng)):
        nz = sum(1 for r in F for x in r if x)
        assert nz >= 2, f"测试台错误：SAT 块 {j} 只有 {nz} 个非零系数"
        words, _ = await run_block(h, F)
        got = M.unpack_res(words)
        e = idct(F)
        for y in range(8):
            for x in range(8):
                g = got[y][x]
                if not -256 <= g <= 255:
                    probs.append(f"块 {j}（{kind}）f[{y}][{x}] = {g} 超出 -256..255（RES{(8 * y + x) // 4} = "
                                 f"{words[(8 * y + x) // 4]:#018x}）")
                if e[y][x] > 256:
                    n_hi += 1
                    n_hi_near += e[y][x] <= 262
                    if g != 255:
                        probs.append(f"块 {j}（{kind}）f[{y}][{x}]：精确值 {e[y][x]:.4f} > 256，输出 {g}，应为 255")
                elif e[y][x] < -257:
                    n_lo += 1
                    n_lo_near += e[y][x] >= -263
                    if g != -256:
                        probs.append(f"块 {j}（{kind}）f[{y}][{x}]：精确值 {e[y][x]:.4f} < -257，输出 {g}，应为 -256")
        probs += judge(f"SAT 块 {j}（{kind}）", F, words)
        if len(probs) > 20:
            break
    dut._log.info(f"精确值 > 256 的像素 {n_hi}（其中 ≤ 262 的 {n_hi_near}），< -257 的 {n_lo}（其中 ≥ -263 的 {n_lo_near}）")
    assert not probs, "；".join(probs[:6])
    assert n_hi_near >= 120 and n_lo_near >= 120, \
        f"测试台覆盖不足：阈值外附近的像素 > 256 侧 {n_hi_near}，< -257 侧 {n_lo_near}，各要 ≥ 120"


# ------------------------------------------------------------------------------------------------------------------
def rand_block(rng, kind):
    if kind == "full":
        return [[rng.randint(-2048, 2047) for _ in range(8)] for _ in range(8)]
    if kind == "sparse":
        return [[rng.randint(-2048, 2047) if rng.random() < 0.1 else 0 for _ in range(8)] for _ in range(8)]
    if kind == "extreme":
        return [[rng.choice((-2048, 2047)) for _ in range(8)] for _ in range(8)]
    raise ValueError(kind)


@cocotb.test()
async def test_stream(dut):
    """复位一次后连续处理：(a) 未启动就读 RES 读到 0；三种节奏——每沿一个访问（写完 COEF15 下一沿就读 RES0）、
    每个访问前空 200..260 沿、随机间隔；(b) 只写一部分系数就读 RES 读到上一块的结果；(c) 结果读第二遍（乱序）不变；
    (e) 上一块还在算时写下一块的系数。每块的结果与它自己的系数按 §3 模型逐位相同、与双精度参考相差 ≤ 1；
    每块之后 BLOCK_COUNT 正好加 1；每次读在 1023 沿内正好一拍 reg_rvalid（总线主机判定）。"""
    h = Host(dut)
    await h.start()
    rng = random.Random(0x57E)
    probs = []
    done = 0

    async def check_count(tag, gap=0):
        cnt, _ = await h.read(M.BLOCK_COUNT, gap)
        assert cnt == done, f"{tag}: BLOCK_COUNT 读到 {cnt}，应为 {done}（每块正好加 1）"

    # (a) 复位后从未启动就读 RES：读到 0
    words, lats = await h.read_block()
    assert words == [0] * 16, f"(a) 复位后未启动就读 RES，读到 {[hex(w) for w in words]}，应全 0"
    await check_count("(a)")

    # 节奏 1：每沿一个访问，写完 COEF15 下一沿就读 RES0
    r1180 = Rand(11)
    prev = None
    for j in range(600):
        F = block(r1180, 256, 255, 1)[0] if j % 2 == 0 else rand_block(rng, ("full", "sparse", "extreme")[j % 3])
        s = await h.write_block(M.coef_words(F))
        t0 = await h.issue_read(M.RES)
        assert t0 == s + 1, f"测试台错误：RES0 读在沿 {t0} 发出，COEF15 写在沿 {s}"
        w0, _, _ = await h.wait_answer()
        rest, _ = await h.read_block(order=range(1, 16))
        words = [w0] + rest[1:]
        done += 1
        probs += judge(f"节奏 1 块 {j}", F, words)
        if prev is not None and words == prev and M.model(F) != M.model(prevF):
            probs.append(f"节奏 1 块 {j}: 读到的是上一块的结果")
        prev, prevF = words, F
        await check_count(f"节奏 1 块 {j}")
        assert not probs, "；".join(probs[:4])

    # 节奏 2：每个访问前空 200..260 沿（写完 COEF15 后也隔这么久才读）；另一块写得慢、读得快
    for j in range(6):
        F = rand_block(rng, ("full", "sparse", "extreme")[j % 3])
        g = lambda: rng.randint(200, 260)
        await h.write_block(M.coef_words(F), gapfn=g)
        words, _ = await h.read_block(gapfn=g)
        done += 1
        probs += judge(f"节奏 2 块 {j}", F, words)
        await check_count(f"节奏 2 块 {j}", gap=rng.randint(200, 260))
    F = rand_block(rng, "full")
    await h.write_block(M.coef_words(F), gap=200)
    words, _ = await h.read_block()
    done += 1
    probs += judge("节奏 2 块（写慢读快）", F, words)
    await check_count("节奏 2 块（写慢读快）", gap=230)
    assert not probs, "；".join(probs[:4])

    # 节奏 3：随机间隔（覆盖在完成前后各个时刻去读）
    gaps = (0, 0, 0, 1, 2, 3, 5, 8, 13, 21, 30, 40, 50, 63, 64, 65, 70, 100)
    for j in range(250):
        F = rand_block(rng, ("full", "sparse", "extreme")[j % 3]) if j % 2 else block(r1180, 300, 300, -1)[0]
        await h.write_block(M.coef_words(F), gapfn=lambda: rng.choice(gaps[:6]))
        words, _ = await h.read_block(gapfn=lambda: rng.choice(gaps))
        done += 1
        probs += judge(f"节奏 3 块 {j}", F, words)
        await check_count(f"节奏 3 块 {j}", gap=rng.choice(gaps))
        assert not probs, "；".join(probs[:4])

    # (b) 只写一部分系数（未启动）就读 RES：读到最近一个完成块的结果；(c) 再读一遍（乱序）不变
    Fp = rand_block(rng, "full")
    await h.write_block(M.coef_words(Fp))
    lastw, _ = await h.read_block()
    done += 1
    probs += judge("(b) 前一块", Fp, lastw)
    Fn = rand_block(rng, "full")
    wn = M.coef_words(Fn)
    for i in range(8):
        await h.write(M.COEF + i, wn[i])
    words, lats = await h.read_block()
    if words != lastw:
        probs.append(f"(b) 只写了 COEF0..7 就读 RES，读到的不是最近完成块的结果（第一个不同 {first_diff(words, lastw)}）")
    order = list(range(16))
    rng.shuffle(order)
    words2, _ = await h.read_block(order=order, gap=3)
    if words2 != lastw:
        probs.append(f"(c) 同一块的结果读第二遍（顺序 {order}）不同（第一个不同 {first_diff(words2, lastw)}）")
    for i in range(8, 16):
        await h.write(M.COEF + i, wn[i])
    words, _ = await h.read_block()
    done += 1
    probs += judge("(b) 分两段写完的块", Fn, words)
    await check_count("(b)(c)")

    # (e) 上一块还在算时写下一块的系数：在途块用启动那一沿的快照
    for j in range(20):
        X = rand_block(rng, ("full", "sparse", "extreme")[j % 3])
        Y = rand_block(rng, "full")
        wy = M.coef_words(Y)
        await h.write_block(M.coef_words(X))
        for i in range(15):
            await h.write(M.COEF + i, wy[i])
        words, _ = await h.read_block()
        done += 1
        probs += judge(f"(e) 块 {j} 的 X（启动后立即改写 COEF0..14）", X, words)
        await h.write(M.COEF + 15, wy[15])
        words, _ = await h.read_block()
        done += 1
        probs += judge(f"(e) 块 {j} 的 Y", Y, words)
        await check_count(f"(e) 块 {j}")
    assert not probs, "；".join(probs[:4])
    METRICS["blocks"] = done
    METRICS["max_read_latency_cycles"] = h.max_latency
    dut._log.info(f"STREAM：{done} 块，读延迟分布 {sorted(h.lat_hist.items())}，共 {h.edge} 沿")


# ------------------------------------------------------------------------------------------------------------------
def adversarial(y, x, s):
    """抄自 ip:vulcan/ip/idct8x8/tests/test_idct8x8.py 的 adversarial()：在输出 (y, x) 处最接近误差界的块
    （系数取两端，符号与其在该位置误差里的权重一致，再拉回使该处精确输出在范围内）。"""
    a = [[round(C[i][k] * 65536) / 65536 for k in range(8)] for i in range(8)]
    m = [[a[y][v] * a[x][u] - C[y][v] * C[x][u] for u in range(8)] for v in range(8)]
    e = [[C[y][v] * C[x][u] for u in range(8)] for v in range(8)]
    F = [[2047 if s * m[v][u] >= 0 else -2048 for u in range(8)] for v in range(8)]
    for _, v, u in sorted(((abs(e[v][u]) / (abs(m[v][u]) + 1e-15), v, u) for v in range(8) for u in range(8)),
                          reverse=True):
        out = sum(e[i][k] * F[i][k] for i in range(8) for k in range(8))
        if abs(out) < 100:
            break
        F[v][u] = clip(round(-(out - e[v][u] * F[v][u]) / e[v][u]), -2048, 2047)
    return F


def func_any_blocks(rng):
    """(kind, F, hi4)：hi4 为 None 时每槽写 16 位补码，否则每槽高 4 位换成 hi4 给的值。"""
    out = []
    for y in range(8):
        for x in range(8):
            for s in (1, -1):
                out.append(("adversarial", adversarial(y, x, s), None))
    for k in range(64):
        for val in (-2048, 2047):
            F = [[0] * 8 for _ in range(8)]
            F[k // 8][k % 8] = val
            out.append(("single", F, None))
    for j in range(3000):
        kind = ("full", "sparse", "extreme")[j % 3]
        out.append((kind, rand_block(rng, kind), None))
    # 高 4 位任意：随机；以及与符号位相反（正数高 4 位全 1、负数全 0），专抓用到 [15:12] 的实现
    for j in range(600):
        kind = ("full", "sparse", "extreme")[j % 3]
        F = rand_block(rng, kind)
        if j % 2:
            hi4 = [rng.randrange(16) for _ in range(64)]
            tag = "hi4_random"
        else:
            hi4 = [0x0 if v < 0 else 0xF for v in M.flat(F)]
            tag = "hi4_inverted"
        out.append((f"{kind}+{tag}", F, hi4))
    adv_hi = [("adversarial+hi4_random", F, [rng.randrange(16) for _ in range(64)]) for _, F, _ in out[:128]]
    return out + adv_hi


@cocotb.test()
async def test_func_any(dut):
    """不是 1180 生成器产生的块：每个输出位置最接近误差界的块（128 个）、单个系数取 -2048/2047（128 个）、
    12 位全范围随机 / 稀疏（10%）/ 各系数取 ±极值（各 1000 个），以及每槽高 4 位为任意值（随机、与符号相反）的写入
    （728 个）：每个输出与双精度 IDCT 取整饱和后相差 ≤ 1，并与 §3 模型（只取低 12 位）逐位相同。"""
    h = Host(dut)
    await h.start()
    rng = random.Random(0xF4A)
    probs = []
    worst = 0
    blocks = func_any_blocks(rng)
    for j, (kind, F, hi4) in enumerate(blocks):
        words, _ = await run_block(h, F, hi4)
        ref = reference(F)
        got = M.unpack_res(words)
        worst = max(worst, max(abs(got[y][x] - ref[y][x]) for y in range(8) for x in range(8)))
        probs += judge(f"FUNC_ANY 块 {j}（{kind}）", F, words, ref)
        if len(probs) > 20:
            break
    cnt, _ = await h.read(M.BLOCK_COUNT)
    dut._log.info(f"FUNC_ANY：{len(blocks)} 块，最大误差 {worst}")
    assert not probs, "；".join(probs[:6])
    assert cnt == len(blocks), f"BLOCK_COUNT 读到 {cnt}，应为 {len(blocks)}"
    METRICS["peak_error"] = worst


# ------------------------------------------------------------------------------------------------------------------
async def measure_D(h, words, c0=None):
    """写一块（COEF15 在沿 s），从 s+1 起每沿读 BLOCK_COUNT，直到它加 1：返回 (D = c - s, 块数加 1 后的值)。
    c0：写之前 BLOCK_COUNT 的值（None：先读一次）。"""
    if c0 is None:
        c0, _ = await h.read(M.BLOCK_COUNT)
    s = await h.write_block(words)
    while True:
        t = await h.issue_read(M.BLOCK_COUNT)
        v, lat, _ = await h.wait_answer()
        assert lat == 1, f"R-2：BLOCK_COUNT 的读（沿 {t}）延迟 {lat} 沿，应为 1"
        if v != c0:
            assert v == (c0 + 1) & MASK64, f"BLOCK_COUNT 从 {c0} 跳到 {v}"
            D = t - 1 - s
            assert 1 <= D <= 64, f"§4：块在沿 {s} 启动、沿 {t - 1} 完成，c-s = {D}，应在 1..64"
            return D, v
        assert t - s <= 80, f"§4：块在沿 {s} 启动，到沿 {t} 读 BLOCK_COUNT 仍未加 1（应 ≤ s+64 完成）"


@cocotb.test()
async def test_spec_regmap(dut):
    """spec §2、§4、§5 的寄存器图与逐沿时序（不对应合同条目）：复位值、ID、未映射序号读 0 且 18 位全译码、
    只读和未映射的写被忽略、COEF 读回低 12 位符号扩展、同沿读写只执行写、普通读延迟正好 1 沿、完成时刻
    c-s 是 1..64 的常数、STATUS 的在途块数、挂起读在 c*+1..c*+3 应答（常数）且读到最后在途块的结果、
    c 和 c+1 两个边界、R-5 的 8 沿启动窗口（IGNORED_COUNT / START_COUNT）。"""
    h = Host(dut)
    await h.start()
    rng = random.Random(0x4E6)
    probs = []

    async def rd(addr, want, tag, gap=0):
        v, lat = await h.read(addr, gap)
        if lat != 1:
            probs.append(f"{tag}: 读序号 {addr} 延迟 {lat} 沿，R-2 规定正好 1 沿")
        if want is not None and v != want:
            probs.append(f"{tag}: 序号 {addr} 读到 {v:#018x}，应为 {want:#018x}")
        return v

    # 复位值
    for a in range(37):
        await rd(a, M.ID_VALUE if a == M.ID else 0, "复位后")
    unm = [37, 38, 63, 64, 100, 255, 256, 1024, 4096, 0xFFFF, 0x10000, 0x10010, 0x10024, 0x20000, 0x20020, 0x20024,
           0x1FF00, 0x1FF06, 0x3FFE0, 0x3FFFF] + [rng.randrange(37, 1 << 18) for _ in range(20)]
    for a in unm:
        await rd(a, 0, "未映射")
    assert not probs, "；".join(probs[:6])

    # COEF 读回：低 12 位符号扩展；写入值高 4 位任意
    cw = [rng.getrandbits(64) for _ in range(15)]
    for i, w in enumerate(cw):
        await h.write(M.COEF + i, w)
    for i, w in enumerate(cw):
        await rd(M.COEF + i, M.coef_readback(w), f"COEF{i} 读回（写入 {w:#018x}）")
    # 同沿 reg_read=reg_write=1：只执行写，读没有应答（多余应答由总线主机判失败）
    wv = rng.getrandbits(64)
    await h.drive(read=1, write=1, addr=M.COEF + 3, wdata=wv)
    await h.idle(5)
    await rd(M.COEF + 3, M.coef_readback(wv), "R-1 同沿读写之后 COEF3")
    assert not probs, "；".join(probs[:6])

    # 完成时刻 D 与 STATUS
    blocks = [rand_block(rng, "full") for _ in range(40)]
    Ds = []
    done = 0
    for j in range(4):
        D, cnt = await measure_D(h, M.coef_words(blocks[j]))
        Ds.append(D)
        done += 1
        assert cnt == done
    assert len(set(Ds)) == 1, f"§4：c-s 应为常数，测到 {Ds}"
    D = Ds[0]
    dut._log.info(f"完成时刻 c - s = {D} 沿")
    METRICS["completion_cycles"] = D
    last = blocks[3]
    await rd(M.STATUS, 0, "空闲时 STATUS")
    # 启动后下一沿读 STATUS：在途 1 块，busy
    await h.write_block(M.coef_words(blocks[4]))
    await rd(M.STATUS, 0x101, "启动后下一沿 STATUS")
    words, _ = await h.read_block()
    done += 1
    probs += judge("STATUS 块", blocks[4], words)
    await rd(M.STATUS, 0, "读完结果后 STATUS")

    # 挂起读：COEF15 在沿 s，读 RES 在 s+1+k；k ≤ D-1 时在途 → 在 c+δ 应答；k = D 时 t = c+1 不在途 → 1 沿
    deltas = []
    for j, k in enumerate((0, 1, D // 2, D - 2, D - 1, D, D + 1)):
        if k < 0:
            continue
        F = blocks[5 + j]
        s = await h.write_block(M.coef_words(F))
        t = await h.issue_read(M.RES + (j % 16), gap=k)
        v, lat, a = await h.wait_answer()
        c = s + D
        want = M.res_words(M.model(F))[j % 16]
        if v != want:
            probs.append(f"挂起读 k={k}: 沿 {t} 读 RES{j % 16} 读到 {v:#018x}，应为这一块的 {want:#018x}")
        if t <= c:
            deltas.append(a - c)
            if not 1 <= a - c <= 3:
                probs.append(f"R-4：沿 {t} 的 RES 读（块在沿 {c} 完成）在沿 {a} 应答，a-c* = {a - c}，应在 1..3")
        elif lat != 1:
            probs.append(f"R-2：沿 {t} 读 RES（块在沿 {c} 完成，已不在途）延迟 {lat}，应为 1")
        rest, _ = await h.read_block()
        done += 1
        probs += judge(f"挂起读 k={k} 的块", F, rest)
    if len(set(deltas)) > 1:
        probs.append(f"R-4：a-c* 应为常数，测到 {deltas}")
    if deltas:
        METRICS["pending_answer_after_completion_cycles"] = deltas[0]
    assert not probs, "；".join(probs[:6])

    # 两块在途：第二块的 16 次写紧跟第一块；在途块数、读到最后一块的结果
    F1, F2 = blocks[20], blocks[21]
    s1 = await h.write_block(M.coef_words(F1))
    s2 = await h.write_block(M.coef_words(F2))
    t = s2 + 1
    n_in = sum(1 for s in (s1, s2) if s <= t - 1 and s + D >= t)
    await rd(M.STATUS, n_in | (0x100 if n_in else 0), f"两块相隔 {s2 - s1} 沿启动后 STATUS（D={D}）")
    words, _ = await h.read_block()
    done += 2
    probs += judge("两块在途后读到的块（应为第二块）", F2, words)
    await rd(M.BLOCK_COUNT, done, "两块在途之后 BLOCK_COUNT")
    s1 = await h.write_block(M.coef_words(F1))
    s2 = await h.write_block(M.coef_words(F2))
    t = await h.issue_read(M.RES + 5)
    v, lat, a = await h.wait_answer()
    done += 2
    if v != M.res_words(M.model(F2))[5]:
        probs.append(f"两块在途时读 RES5：读到 {v:#018x}，应为第二块的结果")
    if deltas and a - (s2 + D) != deltas[0]:
        probs.append(f"R-4：两块在途时挂起读在沿 {a} 应答，c* = {s2 + D}，a-c* = {a - s2 - D}，单块时为 {deltas[0]}")

    # R-5：启动后 1..7 沿内的 COEF15 写被忽略（但 COEF15 照写），第 8 沿的被接受
    st0 = await rd(M.START_COUNT, None, "START_COUNT")
    ig0 = await rd(M.IGNORED_COUNT, None, "IGNORED_COUNT")
    if st0 != done:
        probs.append(f"START_COUNT 读到 {st0}，应为 {done}")
    if ig0 != 0:
        probs.append(f"IGNORED_COUNT 读到 {ig0}，应为 0")
    P = blocks[22]
    wp = M.coef_words(P)
    await h.write_block(wp)
    for i in range(7):
        await h.write(M.COEF + 15, rng.getrandbits(64))
    Q = [r[:] for r in P]
    q15 = [rng.randint(-2048, 2047) for _ in range(4)]
    Q[7][4:8] = q15
    await h.write(M.COEF + 15, M.coef_words(Q)[15])
    words, _ = await h.read_block()
    done += 2
    probs += judge("R-5：第 8 沿的 COEF15 写启动的块", Q, words)
    await rd(M.START_COUNT, st0 + 2, "R-5 之后 START_COUNT")
    await rd(M.IGNORED_COUNT, ig0 + 7, "R-5 之后 IGNORED_COUNT")
    await rd(M.BLOCK_COUNT, done, "R-5 之后 BLOCK_COUNT")

    # 只读和未映射的写被忽略
    snap = {}
    for a in range(16, 37):
        snap[a] = await rd(a, None, "快照")
    for a in list(range(16, 37)) + unm[:10]:
        await h.write(a, rng.getrandbits(64))
    for a in range(16, 37):
        await rd(a, snap[a], f"写只读序号 {a} 之后")
    for a in unm[:10]:
        await rd(a, 0, "写未映射序号之后")
    assert not probs, "；".join(probs[:6])


@cocotb.test()
async def test_spec_reset(dut):
    """spec R-7（不对应合同条目）：复位沿上 reg_rvalid 为 0、该沿本该应答的读被丢弃；挂起读和在途块被复位丢弃；
    复位后所有寄存器回到复位值；复位后第一个有效沿起立即写一块，结果正确且 c-s ≤ 64。"""
    h = Host(dut)
    await h.start()
    rng = random.Random(0x857)
    F = rand_block(rng, "full")
    await h.write_block(M.coef_words(F))
    words, _ = await h.read_block()
    probs = judge("复位前的块", F, words)

    async def all_reset_values(tag):
        for a in range(37):
            v, lat = await h.read(a)
            want = M.ID_VALUE if a == M.ID else 0
            if v != want or lat != 1:
                probs.append(f"{tag}: 序号 {a} 读到 {v:#018x}（延迟 {lat}），应为 {want:#018x}（延迟 1）")

    # 1) 挂起读期间复位：没有应答（多余 rvalid 由总线主机判失败），在途块被丢弃
    await h.write_block(M.coef_words(rand_block(rng, "full")))
    await h.issue_read(M.RES)
    await h.idle(2)
    await h.reset(2)
    await h.idle(120)
    await all_reset_values("挂起读期间复位之后")
    # 2) 在途块、无挂起读时复位一沿
    await h.write_block(M.coef_words(rand_block(rng, "full")))
    await h.reset(1)
    await h.idle(120)
    await all_reset_values("在途块期间复位之后")
    # 3) 沿 e-1 发出的普通读，沿 e 复位：沿 e 的 reg_rvalid 必须是 0，之后也不应答
    await h.issue_read(M.ID)
    await h.reset(1)
    await h.idle(50)
    # 4) 复位后第一个有效沿起立即写一块
    G = rand_block(rng, "extreme")
    await h.reset(3)
    D, cnt = await measure_D(h, M.coef_words(G), c0=0)     # COEF0 的写就在复位后第一个有效沿
    if cnt != 1:
        probs.append(f"复位后第一块完成后 BLOCK_COUNT = {cnt}，应为 1")
    words, _ = await h.read_block()
    probs += judge("复位后立即写的块", G, words)
    assert not probs, "；".join(probs[:6])
