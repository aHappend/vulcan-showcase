"""movavg 的仿真测试（cocotb 2，顶层 movavg，softreg 端口）。

依据：合同（FUNC、WINDOW_CHANGE、CLEAR、OVERFLOW、NCFG、BACK_TO_BACK）和 spec/architecture.md。
每个测试先复位，再按逐沿调度表驱动总线；每个读都由 movavg_ref.BusChecker 全位比较（OUT 字的 VALID、SEQ、n、
平均值和 0 位；STATUS 的每个字段），READY 和 OUT 的有效与否只按 spec 的范围约束（输出在接受沿后至多 64 拍
进入缓冲，读应答在 1..3 拍内、拍数固定）。每个测试都检查设计必须做出的响应（读应答和算出的输出），所以
什么都不做的设计过不了。
"""
import random

import cocotb

from movavg_bench import Sched, run_sched, RD, WR
from movavg_ref import (REG_ID, REG_CTRL, REG_N, REG_SAMPLE, REG_OUT, REG_STATUS, REG_DROP, REG_ACC,
                        REG_POP, CTRL_CLEAR_HIST, CTRL_CLEAR_FLAGS, VIS_MAX, s16, gen_rand, gen_alt,
                        gen_step, gen_class, selfcheck_rounding, decode_out)

TOP = "movavg"


def mkrng():
    # cocotb 在每个测试开始时按 RANDOM_SEED 和测试名给 random 定种子：同一测试每次抽到同样的数
    return random.Random(random.getrandbits(64))


def fields(w):
    return (w >> 63) & 1, (w >> 32) & 0xFFFF, (w >> 16) & 0x1FF, s16(w)


def expect_all_popped(r, want_count, what):
    got = r.chk.n_out_valid
    assert got == want_count, "%s: %d outputs were popped valid and compared, want %d" % (what, got, want_count)


def assert_seq_consecutive(words, what):
    for i in range(1, len(words)):
        a = (words[i - 1] >> 32) & 0xFFFF
        b = (words[i] >> 32) & 0xFFFF
        assert b == (a + 1) & 0xFFFF, "%s: output %d has SEQ %d after SEQ %d, want consecutive" % (what, i, b, a)


# ----------------------------------------------------------------------------------------------- FUNC

@cocotb.test()
async def test_func__sweep_n(dut):
    """N = 1..256 每一个：清空、设 N、写 N + 4..40 个随机样本（从不满 N 起），全部弹出全位比较。"""
    assert selfcheck_rounding()
    rng = mkrng()
    s = Sched(rng, gaps=(0, 0, 1, 2))
    s.start()
    total = 0
    for N in range(1, 257):
        s.clear()
        s.setn(N)
        k = N + rng.randint(4, 40)
        s.samples_(gen_rand(rng, k))
        s.drain(k)
        total += k
    r = await run_sched(dut, s)
    expect_all_popped(r, total, "sweep of N = 1..256")


@cocotb.test()
async def test_func__classes(dut):
    """全 32767、全 −32768、正负交替（含 ±极值）、阶跃（最小到最大和反向、随机、多级）、舍入平局的小值、靠近两端的随机，
    在 N = 1、2、3、4、8、16、31、64、127、128、129、200、255、256 上，每次从清空起。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0, 1))
    s.start()
    total = 0
    cases = 0
    for N in (1, 2, 3, 4, 8, 16, 31, 64, 127, 128, 129, 200, 255, 256):
        seqs = [
            [32767] * (N + 20),
            [-32768] * (N + 20),
            gen_alt(rng, N + 21, "ext"),
            gen_alt(rng, N + 21, "ext_neg_first"),
            gen_alt(rng, N + 20, "pair"),
            gen_alt(rng, N + 20, "sym"),
            gen_rand(rng, N + 30, "small"),
            gen_rand(rng, N + 30, "edges"),
        ]
        for kind in ("min2max", "max2min", "rand"):
            at = rng.randint(1, N + 5)
            seqs.append(gen_step(rng, at + N + 10, kind, at))
        seqs.append(gen_step(rng, 2 * N + 40, "multi"))
        for xs in seqs:
            s.clear()
            s.setn(N)
            s.samples_(xs)
            s.drain(len(xs))
            total += len(xs)
            cases += 1
    r = await run_sched(dut, s)
    expect_all_popped(r, total, "input classes (%d sequences)" % cases)


@cocotb.test()
async def test_func__long(dut):
    """一次清空之后写 70,000 个样本（超过 65,536：SEQ 回绕、历史下标回绕），边写边弹出，中途约每 800 个改一次 N，
    输入按段换类别；每个输出全位比较（含 SEQ 和 n）。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    s.clear()
    s.setn(rng.randint(1, 256))
    total = 70000
    lag = 40
    vals = []
    while len(vals) < total:
        vals += gen_class(rng, rng.choice(("RAND", "RAND", "MAX", "MIN", "ALT", "STEP")), rng.randint(200, 3000))
    vals = vals[:total]
    popped = 0
    for i, x in enumerate(vals):
        if i == lag:
            s.wait_done()
        if rng.random() < 1.0 / 800:
            s.setn(rng.choice((1, 2, 255, 256, rng.randint(1, 256))))
        s.sample(x, junk=rng.random() < 0.1)
        if i >= lag:
            s.pop()       # 弹出的是 lag 个样本（约 80 拍）之前写的那个：一定已算完
            popped += 1
    s.drain(total - popped)
    r = await run_sched(dut, s)
    expect_all_popped(r, total, "long sequence")
    words = [w for _, w in r.chk.popped_log]
    assert_seq_consecutive(words, "long sequence")
    assert (words[65536] >> 32) & 0xFFFF == 0, "output 65536 has SEQ %d, want 0 (mod 65536)" % ((words[65536] >> 32) & 0xFFFF)


@cocotb.test()
async def test_func__regmap(dut):
    """寄存器译码：ID 常数，只写寄存器读为 0，未映射的下标（含 SAMPLE/N/CTRL 的高位别名）读为 0、写被忽略；
    写只读寄存器（OUT、STATUS、计数）不弹出、不改变状态。只有写下标 3 才产生输出。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0, 1))
    s.start()
    unmapped = [9, 10, 11, 15, 16, 0x100, 0x103, 0x1003, 0x10003, 0x20003, 0x20004, 0x30002, 0x3FFFF,
                0x3FFFB, 0x2FFFF] + [rng.randint(9, 0x3FFFF) for _ in range(40)]
    s.setn(5)
    s.samples_(gen_rand(rng, 12))
    s.wait_done()
    for a in (REG_ID, REG_CTRL, REG_N, REG_SAMPLE, REG_STATUS, REG_DROP, REG_ACC, REG_POP):
        s.r(a)
    for a in unmapped:
        s.r(a)
    # 写别名与只读寄存器：都必须被忽略（下标 3 的别名不能产生输出，N/CTRL 的别名不能改 N 或清空）
    for a in unmapped:
        s.w(a, rng.choice((0x3, 0x7, 0x1_0000_0003, rng.getrandbits(64))))
    for a in (REG_ID, REG_OUT, REG_STATUS, REG_DROP, REG_ACC, REG_POP):
        s.w(a, rng.getrandbits(64))
        s.r(REG_STATUS)
    s.r(REG_N)
    s.r(REG_ID)
    s.samples_(gen_rand(rng, 8))
    s.drain(20)
    for a in (REG_ACC, REG_POP, REG_N):
        s.r(a)
    r = await run_sched(dut, s)
    expect_all_popped(r, 20, "register map")


# ---------------------------------------------------------------------------------------- WINDOW_CHANGE

@cocotb.test()
async def test_window_change__example(dut):
    """合同的例子：N=4 写 10、20、30、40，改 N=2 写 50 得 45，改回 N=4 写 60 得 45。背靠背一次，每步等算完一次。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    for settle in (False, True):
        s.clear()
        s.setn(4)
        for x in (10, 20, 30, 40):
            s.sample(x)
            if settle:
                s.wait_done()
        s.setn(2)
        s.sample(50)
        if settle:
            s.wait_done()
        s.setn(4)
        s.sample(60)
        s.drain(6)
    r = await run_sched(dut, s)
    words = [w for _, w in r.chk.popped_log]
    assert len(words) == 12, "contract example: %d outputs popped, want 12" % len(words)
    for half in (words[:6], words[6:]):
        got = [fields(w) for w in half]
        want = [(1, i, n, a) for i, (n, a) in enumerate(((1, 10), (2, 15), (3, 20), (4, 25), (2, 45), (4, 45)))]
        assert got == want, "contract example: (VALID, SEQ, n, avg) got %s, want %s" % (got, want)


async def _window_cases(dut, rng, cases, what):
    s = Sched(rng, gaps=(0, 0, 1))
    s.start()
    total = 0
    for plan in cases:
        s.clear()
        n_written = 0
        for (N, k) in plan:
            s.setn(N)
            s.samples_(gen_rand(rng, k))
            n_written += k
        assert n_written <= 1000
        s.drain(n_written)
        total += n_written
    r = await run_sched(dut, s)
    expect_all_popped(r, total, what)


@cocotb.test()
async def test_window_change__grow(dut):
    """窗口变大：N1 下写 k1 个（0..400，历史可超过 256），改成更大的 N2 写 k2 个。"""
    rng = mkrng()
    cases = []
    for i in range(70):
        n1 = rng.randint(1, 255) if i else 1
        n2 = rng.randint(n1 + 1, 256) if i != 1 else 256
        cases.append([(n1, rng.randint(0, 400)), (n2, rng.randint(1, 300))])
    cases.append([(1, 300), (256, 300)])
    cases.append([(10, 5), (256, 300)])      # 改大时已有样本数小于 N2
    await _window_cases(dut, rng, cases, "window grows")


@cocotb.test()
async def test_window_change__shrink(dut):
    """窗口变小：N1 下写 k1 个，改成更小的 N2 写 k2 个（含改成 1）。"""
    rng = mkrng()
    cases = []
    for i in range(70):
        n1 = rng.randint(2, 256)
        n2 = rng.randint(1, n1 - 1) if i % 5 else 1
        cases.append([(n1, rng.randint(0, 400)), (n2, rng.randint(1, 300))])
    cases.append([(256, 400), (1, 50)])
    cases.append([(256, 3), (2, 50)])
    await _window_cases(dut, rng, cases, "window shrinks")


@cocotb.test()
async def test_window_change__multi(dut):
    """一组内连续改 3 到 8 次（每段 0..80 个样本，含 0 个：连着改两次），另有每个样本前都改 N 的序列。"""
    rng = mkrng()
    cases = []
    for _ in range(50):
        cases.append([(rng.choice((1, 2, 255, 256, rng.randint(1, 256))), rng.randint(0, 80))
                      for _ in range(rng.randint(4, 9))])
    cases.append([(rng.randint(1, 256), 1) for _ in range(400)])
    cases.append([(256 if i % 2 else 1, 1) for i in range(400)])
    await _window_cases(dut, rng, cases, "window changed several times")


@cocotb.test()
async def test_window_change__shrink_then_grow(dut):
    """先缩小、再放大到超过缩小期间写入的样本数：放大后的窗口要包括缩小之前写入的样本。"""
    rng = mkrng()
    cases = [[(4, 4), (2, 1), (4, 1)], [(200, 300), (3, 10), (100, 120)], [(256, 300), (1, 1), (256, 300)]]
    for _ in range(45):
        n1 = rng.randint(30, 256)
        k1 = rng.randint(n1 // 2, 400)
        n2 = rng.randint(1, 20)
        k2 = rng.randint(1, 30)
        n3 = rng.randint(max(n2, k2) + 1, 256)
        cases.append([(n1, k1), (n2, k2), (n3, rng.randint(1, 250))])
    await _window_cases(dut, rng, cases, "shrink then grow")


# ------------------------------------------------------------------------------------------------ CLEAR

@cocotb.test()
async def test_clear__basic(dut):
    """清空前有历史、有在算的样本、有未读的输出、标志和丢弃计数非 0；清空后输出缓冲空、N 不变、标志和计数不变、
    ACCEPTED/POPPED 不变，之后的样本从 1 个起（SEQ 0，n = 1, 2, ...）。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    # 先做出溢出和 N_ERR
    s.setn(50)
    s.samples_(gen_rand(rng, 1030))
    s.setn(0)
    s.wait_done()
    s.status()
    s.r(REG_DROP)
    s.clear()
    s.status()
    s.r(REG_N)
    s.r(REG_DROP)
    # 再做出历史、未读输出和在算的样本
    s.samples_(gen_rand(rng, 300))
    s.wait_done()
    for _ in range(100):
        s.pop()
    s.samples_(gen_rand(rng, 5))
    s.clear()              # 紧跟在样本写之后：5 个在算、200 个未读
    s.pop()
    s.status()
    s.r(REG_N)
    s.r(REG_DROP)
    s.r(REG_ACC)
    s.r(REG_POP)
    first = [rng.randint(-32768, 32767) for _ in range(60)]
    s.samples_(first)
    s.drain(60)
    s.clear_flags()
    s.status()
    s.r(REG_DROP)
    r = await run_sched(dut, s)
    words = [w for _, w in r.chk.popped_log][-60:]
    v, seq, n, a = fields(words[0])
    assert (seq, n, a) == (0, 1, first[0]), \
        "first output after clear: SEQ %d n %d avg %d, want SEQ 0 n 1 avg %d" % (seq, n, a, first[0])
    got_n = [fields(w)[2] for w in words]
    assert got_n == [min(i + 1, 50) for i in range(60)], "n after clear: %s, want 1..50 then 50 (N kept)" % got_n


@cocotb.test()
async def test_clear__timing(dut):
    """清空与在算样本的每一种相对时刻：样本写之后等 d = 0..72 拍再清空（某个 d 会让清空和输出完成同沿），
    清空之前的输出一个都不能出现，清空后的样本从 c = 1 起。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    total = 0
    for d in range(0, 73):
        s.clear()
        s.setn(rng.randint(2, 256))
        pre = rng.randint(5, 40)
        s.samples_(gen_rand(rng, pre))
        s.drain(pre)
        total += pre
        s.samples_(gen_rand(rng, rng.randint(1, 3)))
        s.idle(d)
        s.clear()
        if d % 2:
            s.status()
        xs = gen_rand(rng, 3)
        s.samples_(xs)
        s.drain(3)
        total += 3
    r = await run_sched(dut, s)
    expect_all_popped(r, total, "clear at every delay after a sample")


@cocotb.test()
async def test_clear__ctrl_bits(dut):
    """CTRL 的位：0 和只有其他位的写什么也不做；bit0 清历史（其他位忽略）；bit1 只清标志；两位一起两件事都做。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0, 1))
    s.start()
    total = 0
    for bits in (0x0, 0xFC, 0x4, 0x8000_0000_0000_0000, 0x5, 0x2, 0x3, 0xFFFF_FFFF_FFFF_FFFF, 0x1, 0x6, 0x7):
        s.setn(rng.randint(2, 256))
        s.setn(300)                       # N_ERR
        k = rng.randint(20, 60)
        s.samples_(gen_rand(rng, k))
        s.wait_done()
        p = rng.randint(0, k)
        for _ in range(p):
            s.pop()
        s.status()
        s.clear(bits)
        s.status()
        s.r(REG_N)
        more = gen_rand(rng, 10)
        s.samples_(more)
        s.wait_done()
        s.status()
        if bits & 1:
            s.drain(10)
            total += p + 10
        else:
            s.drain(k - p + 10)
            total += k + 10
        s.clear(CTRL_CLEAR_HIST | CTRL_CLEAR_FLAGS)
    r = await run_sched(dut, s)
    expect_all_popped(r, total, "CTRL bits")


@cocotb.test()
async def test_clear__then_access(dut):
    """清空的下一拍就是样本写、弹出读或读 STATUS：样本是清空后的第 1 个，弹出读读空。随机 300 次。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    for _ in range(300):
        s.setn(rng.randint(1, 256))
        s.samples_(gen_rand(rng, rng.randint(0, 12)))
        if rng.random() < 0.5:
            s.idle(rng.randint(0, 70))
        s.clear()
        for op in rng.sample(("S", "P", "T", "S", "S"), rng.randint(1, 5)):
            if op == "S":
                s.sample(rng.randint(-32768, 32767))
            elif op == "P":
                s.pop()
            else:
                s.status()
        s.wait_done()
        for _ in range(8):
            s.pop()
        s.status()
    await run_sched(dut, s)


# --------------------------------------------------------------------------------------------- OVERFLOW

@cocotb.test()
async def test_overflow__fill(dut):
    """一拍一个地写 1024 个样本，再写 10 个（缓冲按 OCC 满，在算的也算）：后 10 个丢弃、不入历史，OVERFLOW=1、
    DROP_COUNT=10；弹出一个后再写一个被接受，再写一个又丢；全部弹出后读空返回 0、不弹出。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    s.setn(8)
    s.samples_(gen_rand(rng, 1024, "small"))
    for _ in range(10):
        s.sample(32767)                    # 丢弃：若进了历史，后面的平均值会大很多
    s.status()
    s.wait_done()
    s.status()
    s.r(REG_DROP)
    s.r(REG_ACC)
    s.pop()
    s.sample(-5)
    s.sample(32767)                        # 又满了：丢弃
    s.r(REG_DROP)
    s.wait_done()
    s.status()
    for _ in range(1024):
        s.pop()
    for _ in range(4):
        s.pop()                            # 读空
    s.status()
    s.r(REG_POP)
    s.r(REG_DROP)
    r = await run_sched(dut, s)
    expect_all_popped(r, 1025, "fill to 1024")
    assert r.chk.drop == 11 and r.chk.n_out_invalid >= 4
    last = r.chk.popped_log[-1][1]
    assert fields(last)[1] == 1024, "the sample written after the pop: SEQ %d, want 1024 (dropped ones take no SEQ)" % fields(last)[1]


@cocotb.test()
async def test_overflow__sticky(dut):
    """OVERFLOW 粘滞：多次读 STATUS、弹空、CLEAR_HIST 都不清它，CLEAR_FLAGS 清它并把 DROP_COUNT 清 0；再溢出时从 0 计。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0, 1))
    s.start()
    s.setn(256)
    for rnd in range(2):
        s.samples_(gen_rand(rng, 1024 + 3 + rnd * 5))
        s.wait_done()
        for _ in range(3):
            s.status()
        s.r(REG_DROP)
        for _ in range(1024):
            s.pop()
        s.status()
        s.clear()
        s.status()
        s.r(REG_DROP)
        s.clear_flags()
        s.status()
        s.r(REG_DROP)
    r = await run_sched(dut, s)
    expect_all_popped(r, 2048, "sticky overflow")


@cocotb.test()
async def test_overflow__empty_read(dut):
    """读空：复位后和弹空后读 OUT 返回全 0、POPPED 不变、STATUS 不变；写一个样本后每拍读 OUT，恰好弹出一次。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    for _ in range(5):
        s.pop()
    s.r(REG_POP)
    s.status()
    for _ in range(40):
        s.sample(rng.randint(-32768, 32767))
        for _ in range(VIS_MAX + 4):
            s.pop()                     # 前几次可能无效，恰好一次有效，之后都必须无效
        s.r(REG_POP)
        s.status()
    r = await run_sched(dut, s)
    expect_all_popped(r, 40, "pop every cycle after one sample")


@cocotb.test()
async def test_overflow__wrap(dut):
    """不清空连续三轮写满 1024、弹空 1024（缓冲读写指针回绕），每轮再多写几个被丢弃。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    s.setn(256)
    for rnd in range(3):
        s.samples_(gen_rand(rng, 1024 + rnd + 1))
        s.wait_done()
        s.status()
        for _ in range(1024):
            s.pop()
        s.status()
        s.r(REG_DROP)
    r = await run_sched(dut, s)
    expect_all_popped(r, 3072, "buffer wrap")
    assert r.chk.drop == 6


# ------------------------------------------------------------------------------------------------- NCFG

@cocotb.test()
async def test_ncfg__reset_values(dut):
    """复位后每个寄存器的值（N=1，STATUS、计数为 0，OUT 空），N=1 时输出就是样本本身（n=1）。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0, 1, 2))
    s.start()
    for a in (REG_ID, REG_CTRL, REG_N, REG_SAMPLE, REG_OUT, REG_STATUS, REG_DROP, REG_ACC, REG_POP):
        s.r(a)
    xs = gen_rand(rng, 60) + [32767, -32768, 0, -1, 1]
    s.samples_(xs)
    s.drain(len(xs))
    s.r(REG_N)
    r = await run_sched(dut, s)
    got = [fields(w) for _, w in r.chk.popped_log]
    want = [(1, i, 1, x) for i, x in enumerate(xs)]
    assert len(got) == len(want), "N=1 after reset: %d outputs popped, want %d" % (len(got), len(want))
    for i, (g, w) in enumerate(zip(got, want)):
        assert g == w, "N=1 after reset: output %d (VALID, SEQ, n, avg) got %s, want %s" % (i, g, w)


@cocotb.test()
async def test_ncfg__invalid(dut):
    """写 0、257 及以上、高位有 1 的值：N 不变，N_ERR 置 1 且粘滞；之后的样本按原 N；CLEAR_FLAGS 清 N_ERR；1 和 256 生效。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0, 1))
    s.start()
    bad = [0, 257, 258, 511, 512, 513, 0x3FF, 0xFFFF, 0x1_0000_0001, 0x8000_0000_0000_0001,
           0xFFFF_FFFF_FFFF_FFFF, 0x100_0000_0000_0010, (1 << 16) | 1, (1 << 9) | 4, 0x1_0000_0000]
    bad += [(rng.getrandbits(55) << 9) | rng.randint(1, 256) for _ in range(10)]
    good = [37, 1, 256, 255, 2, 128, 100]
    total = 0
    for i, g in enumerate(good):
        s.setn(g)
        s.r(REG_N)
        s.status()
        ks = 0
        for b in rng.sample(bad, 4) if i else bad:
            s.setn(b)
            s.r(REG_N)
            s.status()
            k = rng.randint(1, 5)
            s.samples_(gen_rand(rng, k))
            ks += k
        s.drain(ks)            # 这些样本都按 N = g 算
        total += ks
        s.r(REG_N)
        s.clear()                      # CLEAR_HIST 不清 N_ERR
        s.status()
        k = g + 3
        s.samples_(gen_rand(rng, k))
        total += k
        s.wait_done()
        s.clear_flags()
        s.status()
        s.r(REG_N)
        s.wait_done()
        for _ in range(1024):
            s.pop()
        s.status()
        s.clear()
    r = await run_sched(dut, s)
    expect_all_popped(r, total, "invalid N")


@cocotb.test()
async def test_ncfg__reset_midstream(dut):
    """有 N、标志、在算和未读的输出时复位（5 拍、2 拍、1 拍）：复位前最后几拍的读不再应答，复位拍里的访问被忽略，
    复位后寄存器回到复位值，N=1 直通。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    for cycles in (5, 2, 1):
        s.setn(77)
        s.setn(0)
        s.samples_(gen_rand(rng, 1030))
        s.wait_done()
        for _ in range(10):
            s.pop()
        s.samples_(gen_rand(rng, 4))
        s.pop()
        s.status()
        s.r(REG_N)
        s.reset(cycles, with_access=[(WR, REG_SAMPLE, 0x1234), (WR, REG_N, 9), (RD, REG_OUT, 0),
                                     (WR, REG_CTRL, 0), (RD, REG_STATUS, 0)])
        for a in (REG_N, REG_STATUS, REG_OUT, REG_DROP, REG_ACC, REG_POP, REG_ID):
            s.r(a)
        xs = gen_rand(rng, 20)
        s.samples_(xs)
        s.drain(20)
        s.r(REG_ACC)
    r = await run_sched(dut, s)
    words = [w for _, w in r.chk.popped_log][-20:]
    got = [fields(w) for w in words]
    assert got == [(1, i, 1, x) for i, x in enumerate(xs)], "after reset, N=1: got %s" % got[:5]


# ------------------------------------------------------------------------------------------ BACK_TO_BACK

@cocotb.test()
async def test_back_to_back__random(dut):
    """每拍一个访问的随机流：样本写、改 N、弹出读、读 STATUS 和其他寄存器、偶尔清空和清标志，分阶段填满和弹空，
    缓冲在满的边上来回。检查器按总线顺序核对每个读（丢弃只在 OCC = 1024 时）。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    phases = ["fill", "mix", "drain", "edge", "mix", "fill", "edge", "drain", "mix", "edge", "drain"] * 2
    for ph in phases:
        if ph == "edge":
            for _ in range(1100):            # 先写满（多出来的被丢弃），再在满的边上来回
                s.sample(rng.randint(-32768, 32767))
        for _ in range(rng.randint(1500, 3000)):
            x = rng.random()
            if ph == "fill":
                w = (0.80, 0.86, 0.93, 0.97)
            elif ph == "drain":
                w = (0.15, 0.20, 0.85, 0.95)
            elif ph == "edge":
                w = (0.50, 0.53, 0.97, 0.99)
            else:
                w = (0.45, 0.55, 0.85, 0.95)
            if x < w[0]:
                s.sample(rng.randint(-32768, 32767), junk=rng.random() < 0.2)
            elif x < w[1]:
                s.setn(rng.choice((1, 2, 255, 256, rng.randint(1, 256), rng.randint(1, 256))))
            elif x < w[2]:
                s.pop()
            elif x < w[3]:
                s.status()
            else:
                y = rng.random()
                if y < 0.5:
                    s.r(rng.choice((REG_N, REG_DROP, REG_ACC, REG_POP, REG_ID)))
                elif y < 0.75:
                    s.clear_flags()
                elif y < 0.80 and ph == "mix":
                    s.clear()
                elif y < 0.80:
                    s.status()
                else:
                    s.setn(rng.choice((0, 257, 1 << 40)))
    s.wait_done()
    s.status()
    for _ in range(1030):
        s.pop()
    s.status()
    r = await run_sched(dut, s)
    assert r.chk.n_out_valid > 10000 and r.chk.n_dropped > 0, \
        "random stream: %d valid pops, %d drops: the stream did not reach what it was meant to" % (r.chk.n_out_valid, r.chk.n_dropped)


@cocotb.test()
async def test_back_to_back__n_then_sample(dut):
    """改 N 的下一拍就写样本（样本用新 N），样本的下一拍就改 N（在算的样本用旧 N）。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    total = 0
    for rnd in range(3):
        s.clear()
        for i in range(500):
            s.setn(rng.choice((1, 2, 255, 256, rng.randint(1, 256))))
            s.sample(rng.randint(-32768, 32767))
            if rng.random() < 0.3:
                s.sample(rng.randint(-32768, 32767))
                total += 1
        total += 500
        s.wait_done()
        for _ in range(1024):     # 本轮在缓冲里的不到 1024 个：多出来的弹出读读空
            s.pop()
        s.status()
    r = await run_sched(dut, s)
    expect_all_popped(r, total, "N write then sample")


@cocotb.test()
async def test_back_to_back__write_then_read(dut):
    """样本写的下一拍读 STATUS 或读 OUT（VALID=0 或 1 都可以，VALID=1 时整个字必须是下一个期望输出），
    以及写后连着读几次 OUT。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    s.setn(rng.randint(1, 256))
    for i in range(600):
        s.sample(rng.randint(-32768, 32767))
        k = rng.choice(("T", "P", "PP", "PPP", "TP", "PT"))
        for c in k:
            s.pop() if c == "P" else s.status()
        if rng.random() < 0.1:
            s.setn(rng.randint(1, 256))
        if rng.random() < 0.05:
            s.idle(rng.randint(1, 70))
    s.wait_done()
    s.status()
    for _ in range(620):
        s.pop()
    s.status()
    r = await run_sched(dut, s)
    expect_all_popped(r, 600, "write then read")


@cocotb.test()
async def test_back_to_back__pop_burst(dut):
    """1024 个输出算好后，一拍一个连续弹出 1024 次，每次恰好弹出一个（SEQ 连续），再弹 5 次读空；做两轮。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    for rnd in range(2):
        s.clear()
        s.setn(rng.randint(1, 256))
        s.samples_(gen_rand(rng, 1024))
        s.wait_done()
        for _ in range(1024 + 5):
            s.pop()
        s.status()
    r = await run_sched(dut, s)
    expect_all_popped(r, 2048, "pop burst")
    words = [w for _, w in r.chk.popped_log]
    assert_seq_consecutive(words[:1024], "pop burst 1")
    assert_seq_consecutive(words[1024:], "pop burst 2")


@cocotb.test()
async def test_back_to_back__ready_latency(dut):
    """单个样本（以及 2..5 个连写）之后每拍读 STATUS 70 拍：READY 不早于接受沿后一拍计入，接受沿后 64 拍内一定计入，
    只增不减；之后弹出。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    total = 0
    for i in range(30):
        s.setn(rng.randint(1, 256))
        k = 1 if i < 15 else rng.randint(2, 5)
        s.samples_(gen_rand(rng, k))
        for _ in range(VIS_MAX + 5):
            s.status()
        for _ in range(k):
            s.pop()
        total += k
        s.status()
    r = await run_sched(dut, s)
    expect_all_popped(r, total, "READY timing")


@cocotb.test()
async def test_back_to_back__full_edge(dut):
    """缓冲满（OCC = 1024，READY = 1024）时：弹出读的下一拍写样本被接受；没有弹出时写样本被丢弃；样本写的下一拍弹出。"""
    rng = mkrng()
    s = Sched(rng, gaps=(0,))
    s.start()
    s.setn(rng.randint(1, 256))
    s.samples_(gen_rand(rng, 1024))
    s.wait_done()
    s.status()
    for i in range(600):
        c = rng.random()
        if c < 0.6:
            s.pop()
            s.sample(rng.randint(-32768, 32767))
        elif c < 0.8:
            s.sample(rng.randint(-32768, 32767))   # 满：丢弃（除非前面弹出过）
            s.pop()
        else:
            s.sample(rng.randint(-32768, 32767))
            s.status()
        if rng.random() < 0.05:
            s.idle(VIS_MAX)
    s.wait_done()
    s.status()
    s.r(REG_DROP)
    for _ in range(1030):
        s.pop()
    s.status()
    r = await run_sched(dut, s)
    assert r.chk.n_dropped > 50 and r.chk.n_out_valid > 1300, \
        "full edge: %d drops, %d valid pops" % (r.chk.n_dropped, r.chk.n_out_valid)
