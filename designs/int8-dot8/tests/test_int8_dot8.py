"""Tests of int8_dot8 (the delivered top) from the contract and spec/architecture.md R-1 .. R-13.

Every test drives only the top's ports through dot8_bench.Bench, whose cycle-level reference model computes every
read's expected value at the edge that samples it. Each test starts with a reset whose edges carry garbage writes
and reads, and every test reads values only a working design makes (a null design fails each).
"""
import cocotb

from dot8_bench import (
    A_IDX, B_IDX, DOT_IDX, ACC_IDX, COUNT_IDX, CLEAR_IDX, STATUS_IDX, EXTREME_PAIRS, M32, M64,
    Bench, N, R, RST, W, dot_of, pack, rand_word, s64,
)

TOP = "int8_dot8"
METRICS = {}

ALL_REGS = [A_IDX, B_IDX, DOT_IDX, ACC_IDX, COUNT_IDX, CLEAR_IDX, STATUS_IDX]
UNMAPPED = [7, 8, 9, 15, 16, 0x3F, 0x40, 0x100, 0x1000, 0x10000, 0x10001, 0x20000, 0x20001, 0x20005, 0x3FFF8,
            0x3FFFF, 0x2A5A6]


def allv(x):
    return pack([x] * 8)


async def new_bench(dut, name, strict=False, reset_edges=4):
    b = Bench(dut, name, strict=strict)
    await b.start()
    await b.reset(reset_edges)
    return b


def rotate_reads(n, regs=(DOT_IDX, ACC_IDX, COUNT_IDX, STATUS_IDX), start=0):
    return [R(regs[(start + i) % len(regs)]) for i in range(n)]


def after_reset_checks(n=10):
    """Reads at every edge after a release: DOT, ACC, COUNT, STATUS (each must read 0, R-11)."""
    return rotate_reads(n)


# ---------------------------------------------------------------------------------------------------- FUNC
@cocotb.test()
async def test_func__random(dut):
    """5,000 random launches, each DOT read once (slot: A write or not, B write, DOT read)."""
    b = await new_bench(dut, "func_random")
    rng = b.rng
    ops = [W(CLEAR_IDX, rng.getrandbits(64))]
    n = 5000
    for k in range(n):
        r = rng.random()
        if r < 0.75:
            ops.append(W(A_IDX, rand_word(rng)))
        elif r < 0.9:
            ops.append(R(A_IDX))
        else:
            ops.append(N())
        ops.append(W(B_IDX, rand_word(rng)))
        ops.append(R(DOT_IDX))
    ops += [R(DOT_IDX)] * 8 + [R(ACC_IDX), R(COUNT_IDX), R(STATUS_IDX)]
    await b.run(ops)
    await b.finish()
    missing = [i for i in range(n) if b.dot_reads.get(i, 0) == 0]
    assert not missing, f"{len(missing)} launches' DOT never read (first: launch #{missing[0]}): stimulus error"
    assert b.model.count == n, f"model COUNT {b.model.count}, want {n}"


@cocotb.test()
async def test_func__extremes(dut):
    """All 4^8 = 65,536 assignments of the lane pairs (-128|127) x (-128|127), each DOT read; literal checks."""
    b = await new_bench(dut, "func_extremes")
    rng = b.rng
    ops = [W(CLEAR_IDX, rng.getrandbits(64))]
    n = 4 ** 8
    for c in range(n):
        av = [EXTREME_PAIRS[(c >> (2 * i)) & 3][0] for i in range(8)]
        bv = [EXTREME_PAIRS[(c >> (2 * i)) & 3][1] for i in range(8)]
        ops += [W(A_IDX, pack(av)), W(B_IDX, pack(bv)), R(DOT_IDX)]
    ops += [R(DOT_IDX)] * 8
    # literal known answers, each a lone launch read at t0+6 (R-13)
    lits = [("m128_m128", allv(-128), allv(-128), 0x20000),
            ("m128_p127", allv(-128), allv(127), 0xFFFFFFFFFFFE0400),
            ("p127_m128", allv(127), allv(-128), 0xFFFFFFFFFFFE0400),
            ("p127_p127", allv(127), allv(127), 0x1F808),
            ("lane3_m128", pack([0, 0, 0, -128, 0, 0, 0, 0]), pack([0, 0, 0, -128, 0, 0, 0, 0]), 16384)]
    for tag, a, bb, _ in lits:
        ops += [W(A_IDX, a), W(B_IDX, bb), N(), N(), N(), N(), N(), R(DOT_IDX, tag)]
    ops += [R(ACC_IDX), R(COUNT_IDX)]
    await b.run(ops)
    await b.finish()
    missing = [i for i in range(n) if b.dot_reads.get(i, 0) == 0]
    assert not missing, f"{len(missing)} extreme launches' DOT never read (first #{missing[0]}): stimulus error"
    for tag, a, bb, want in lits:
        got = b.results.get(tag)
        assert got == want, f"{tag}: DOT read {got if got is None else hex(got)}, want {want:#018x} (A={a:#018x} B={bb:#018x})"
    # the all-lanes -128 x -128 launch of the enumeration (c = 0) was read and shows 131072
    assert b.model.launches[0][4] == 131072


# ---------------------------------------------------------------------------------------------------- ACCUM
@cocotb.test()
async def test_accum__through_zero(dut):
    """ACC climbs, passes through exactly 0 and goes negative; ACC/COUNT/STATUS/DOT read at every edge."""
    b = await new_bench(dut, "accum_zero")
    rng = b.rng
    ops = [W(CLEAR_IDX, 1), W(A_IDX, allv(127))]
    seq = [allv(127)] * 3 + [allv(-127)] * 3 + [allv(-128)] * 4  # +129032 x3, -129032 x3 (0), -130048 x4
    seq += [rand_word(rng) for _ in range(40)]
    for i, bw in enumerate(seq):
        ops.append(W(B_IDX, bw))
        ops += rotate_reads(4, start=i)
    ops += rotate_reads(12, regs=(ACC_IDX, COUNT_IDX, STATUS_IDX, DOT_IDX))
    # a second climb from negative values through zero to positive, A negative
    ops += [W(A_IDX, allv(-128))]
    for i, bw in enumerate([allv(127)] * 3 + [allv(-128)] * 10):
        ops.append(W(B_IDX, bw))
        ops += rotate_reads(5, regs=(ACC_IDX, COUNT_IDX, STATUS_IDX, DOT_IDX), start=i)
    ops += rotate_reads(12, regs=(ACC_IDX, COUNT_IDX, STATUS_IDX, DOT_IDX))
    acc_seen = []
    orig = b._check_outputs

    def spy(e, rvalid, rdata, reset_edge):
        if rvalid and b.pending and b.pending[0][1] == ACC_IDX:
            acc_seen.append(rdata)
        orig(e, rvalid, rdata, reset_edge)
    b._check_outputs = spy
    await b.run(ops)
    await b.finish()
    assert 0 in acc_seen[3:], "stimulus error: no ACC read of exactly 0 after the climb"
    i0 = acc_seen.index(0, 3)
    assert any(v >> 63 for v in acc_seen[i0:]), "stimulus error: ACC never read negative after zero"
    assert any(0 < s64(v) for v in acc_seen[i0:]), "stimulus error: no positive ACC after zero"


@cocotb.test()
async def test_accum__clear(dut):
    """CLEAR at zero gap, at every offset behind a launch, behind 1..5 launches in flight; reads at every edge."""
    b = await new_bench(dut, "accum_clear")
    rng = b.rng
    ops = []
    # build a non-zero ACC first
    ops += [W(A_IDX, rand_word(rng))] + [W(B_IDX, rand_word(rng)) for _ in range(5)] + [N()] * 6
    # CLEAR at zero gap: ACC read at tc+1, COUNT at tc+2, and the reverse
    ops += [W(CLEAR_IDX, M64), R(ACC_IDX), R(COUNT_IDX), R(STATUS_IDX)]
    ops += [W(B_IDX, rand_word(rng)) for _ in range(3)] + [N()] * 6
    ops += [W(CLEAR_IDX, 0), R(COUNT_IDX), R(ACC_IDX), R(DOT_IDX)]
    # a launch at t0, CLEAR at t0+k, k = 1..9, reads at every edge after
    for k in range(1, 10):
        ops += [W(A_IDX, rand_word(rng)), W(B_IDX, rand_word(rng)), W(B_IDX, rand_word(rng)), N(), N(), N(), N(),
                N(), N()]
        ops += [W(A_IDX, rand_word(rng)), W(B_IDX, rand_word(rng))]
        ops += rotate_reads(k - 1, regs=(ACC_IDX, COUNT_IDX, DOT_IDX, STATUS_IDX))
        ops += [W(CLEAR_IDX, rng.getrandbits(64))]
        ops += rotate_reads(10, regs=(ACC_IDX, COUNT_IDX, DOT_IDX, STATUS_IDX))
    # 1..5 launches in flight on consecutive edges, CLEAR, then a launch at tc+1 and one at tc+3
    for n in range(1, 6):
        ops += [W(A_IDX, rand_word(rng))] + [W(B_IDX, rand_word(rng)) for _ in range(n)]
        ops += [W(CLEAR_IDX, rng.getrandbits(64)), W(B_IDX, rand_word(rng)), R(ACC_IDX), W(B_IDX, rand_word(rng))]
        ops += rotate_reads(12, regs=(ACC_IDX, COUNT_IDX, DOT_IDX, STATUS_IDX), start=n)
    # two CLEARs back to back behind launches, then launches
    ops += [W(B_IDX, rand_word(rng)), W(B_IDX, rand_word(rng)), W(CLEAR_IDX, 1), W(CLEAR_IDX, 2),
            W(B_IDX, rand_word(rng)), R(COUNT_IDX)] + rotate_reads(10, regs=(ACC_IDX, COUNT_IDX, DOT_IDX))
    # CLEAR at a launch's completion edge t0+6 and at t0+5 (priority), many reads
    for k in (5, 6, 7):
        ops += [W(B_IDX, rand_word(rng))] + rotate_reads(k - 1, regs=(COUNT_IDX, ACC_IDX)) + [W(CLEAR_IDX, 0)]
        ops += rotate_reads(8, regs=(ACC_IDX, COUNT_IDX))
    await b.run(ops)
    await b.finish()


@cocotb.test()
async def test_accum__random(dut):
    """20,000 edges of mixed writes (A, B, CLEAR, read-only and unmapped) and reads of every register."""
    b = await new_bench(dut, "accum_random")
    rng = b.rng
    ops = []
    for _ in range(20000):
        r = rng.random()
        if r < 0.25:
            ops.append(W(B_IDX, rand_word(rng)))
        elif r < 0.37:
            ops.append(W(A_IDX, rand_word(rng)))
        elif r < 0.40:
            ops.append(W(CLEAR_IDX, rng.getrandbits(64)))
        elif r < 0.42:
            ops.append(W(rng.choice([DOT_IDX, ACC_IDX, COUNT_IDX, STATUS_IDX] + UNMAPPED), rng.getrandbits(64)))
        elif r < 0.45:
            ops.append(N())
        elif r < 0.95:
            ops.append(R(rng.choice([DOT_IDX, ACC_IDX, COUNT_IDX, STATUS_IDX, ACC_IDX, COUNT_IDX, DOT_IDX])))
        else:
            ops.append(R(rng.choice([A_IDX, B_IDX, CLEAR_IDX] + UNMAPPED)))
    ops += rotate_reads(10)
    await b.run(ops)
    await b.finish()
    assert b.model.count > 0


@cocotb.test()
async def test_accum__reset(dut):
    """Resets of 1..3 edges with launches (and a CLEAR) in flight: nothing lands after the release (R-11)."""
    b = await new_bench(dut, "accum_reset")
    rng = b.rng
    ops = []
    for rnd in range(18):
        n_rst = 1 + rnd % 3
        n_fly = 1 + (rnd // 3) % 6  # 1..6 launches; 6 puts the first at its completion edge
        ops += [W(A_IDX, rand_word(rng))] + [W(B_IDX, rand_word(rng)) for _ in range(4)] + [N()] * 6
        ops += [R(ACC_IDX), R(COUNT_IDX), R(DOT_IDX)]  # non-zero state before
        fly = [W(B_IDX, rand_word(rng)) for _ in range(n_fly)]
        if rnd % 4 == 1:
            fly.insert(1, W(CLEAR_IDX, 3))
        if rnd % 5 == 2:
            fly.append(R(STATUS_IDX))  # a read in flight into the reset edge
        ops += fly + [RST()] * n_rst
        ops += after_reset_checks(10) + [R(A_IDX), R(B_IDX)]
        # behaviour after the release: launches add from 0
        ops += [W(A_IDX, rand_word(rng)), W(B_IDX, rand_word(rng))] + rotate_reads(8, start=rnd)
    await b.run(ops)
    await b.finish()


# ---------------------------------------------------------------------------------------------------- PIPE
def drain_reads():
    return rotate_reads(14) + [R(DOT_IDX, "dot"), R(ACC_IDX, "acc"), R(COUNT_IDX, "count"), R(STATUS_IDX, "st"),
                               N()]


def check_final(b, a_of_launch, b_list, base_acc=0, base_count=0, what=""):
    """Final values against a sum computed apart from the cycle model."""
    want_acc = base_acc
    for a, bw in zip(a_of_launch, b_list):
        want_acc = (want_acc + dot_of(a, bw)) & M64
    want_count = (base_count + len(b_list)) & M32
    want_dot = dot_of(a_of_launch[-1], b_list[-1])
    got = {k: b.results.get(k) for k in ("dot", "acc", "count", "st")}
    assert got["count"] == want_count, f"{what}: COUNT read {got['count']}, want {want_count} (lost or extra launch)"
    assert got["acc"] == want_acc, f"{what}: ACC read {got['acc']:#018x}, want {want_acc:#018x}"
    assert got["dot"] == want_dot, f"{what}: last DOT read {got['dot']:#018x}, want {want_dot:#018x}"
    assert got["st"] == 0, f"{what}: STATUS read {got['st']} after the drain, want 0"


@cocotb.test()
async def test_pipe__b_every_edge(dut):
    """1,200 B writes on consecutive edges (twice), then reads at every edge through the drain."""
    b = await new_bench(dut, "pipe_b")
    rng = b.rng
    for run, (a, p) in enumerate([(rand_word(rng), 0.4), (allv(-128), 1.0)]):
        bl = [rand_word(rng, p) for _ in range(1200)]
        await b.run([W(CLEAR_IDX, rng.getrandbits(64)), W(A_IDX, a)] + [W(B_IDX, x) for x in bl] + drain_reads())
        check_final(b, [a] * len(bl), bl, what=f"run {run} (B every edge)")
    await b.finish()


@cocotb.test()
async def test_pipe__ab_alternate(dut):
    """1,000 pairs: A and B written alternately on 2,000 consecutive edges."""
    b = await new_bench(dut, "pipe_ab")
    rng = b.rng
    al = [rand_word(rng) for _ in range(1000)]
    bl = [rand_word(rng) for _ in range(1000)]
    ops = [W(CLEAR_IDX, 0)]
    for a, x in zip(al, bl):
        ops += [W(A_IDX, a), W(B_IDX, x)]
    await b.run(ops + drain_reads())
    check_final(b, al, bl, what="A/B alternate")
    await b.finish()


@cocotb.test()
async def test_pipe__random_writes(dut):
    """1,500 consecutive edges, each a write of A or B at random; then the drain."""
    b = await new_bench(dut, "pipe_rand")
    rng = b.rng
    a = rand_word(rng)
    ops = [W(CLEAR_IDX, 0), W(A_IDX, a)]
    a_of, bl = [], []
    for _ in range(1500):
        if rng.random() < 0.4:
            a = rand_word(rng)
            ops.append(W(A_IDX, a))
        else:
            x = rand_word(rng)
            ops.append(W(B_IDX, x))
            a_of.append(a)
            bl.append(x)
    await b.run(ops + drain_reads())
    check_final(b, a_of, bl, what="random A/B writes")
    await b.finish()


# ---------------------------------------------------------------------------------------------------- DOT_LATEST
def distinct_pair(rng, a, prev, n=2):
    """B words whose DOTs with A differ from each other and from prev."""
    out, seen = [], {prev}
    while len(out) < n:
        x = rand_word(rng)
        d = dot_of(a, x)
        if d not in seen:
            seen.add(d)
            out.append(x)
    return out


@cocotb.test()
async def test_dot_latest__latency(dut):
    """A lone launch at t0, DOT read at every edge t0+1 .. t0+9: previous through t0+5, new from t0+6."""
    b = await new_bench(dut, "dot_lat")
    rng = b.rng
    firsts = []
    for trial in range(12):
        a = rand_word(rng) if trial else allv(-128)
        prev_b, new_b = distinct_pair(rng, a, None)
        await b.run([W(A_IDX, a), W(B_IDX, prev_b)] + [N()] * 7)
        prev, new = dot_of(a, prev_b), dot_of(a, new_b)
        await b.run([W(B_IDX, new_b)] + [R(DOT_IDX, f"t{trial}_{k}") for k in range(1, 10)])
        await b.finish()
        seq = [b.results[f"t{trial}_{k}"] for k in range(1, 10)]
        first = next((k for k in range(1, 10) if seq[k - 1] == new), None)
        firsts.append(first)
        want = [prev] * 5 + [new] * 4
        assert seq == want, (f"trial {trial}: DOT read at t0+1..t0+9 = {[hex(v) for v in seq]}, want previous "
                             f"{prev:#x} through t0+5 and new {new:#x} from t0+6 (R-5, L = 6)")
    assert set(firsts) == {6}
    METRICS["launch_latency_cycles"] = 6


@cocotb.test()
async def test_dot_latest__sweep(dut):
    """Two launches at gap g = 1..8, DOT read at every free edge: each read shows the newest completed launch."""
    b = await new_bench(dut, "dot_sweep")
    rng = b.rng
    for g in range(1, 9):
        for trial in range(3):
            a = rand_word(rng)
            b0 = rand_word(rng)
            prev = dot_of(a, b0)
            b1, b2 = distinct_pair(rng, a, prev)
            d1, d2 = dot_of(a, b1), dot_of(a, b2)
            await b.run([W(A_IDX, a), W(B_IDX, b0)] + [N()] * 7)
            ops = [W(B_IDX, b1)]  # t0
            tags = {}
            for k in range(1, g + 10):
                if k == g:
                    ops.append(W(B_IDX, b2))
                else:
                    tag = f"g{g}_{trial}_{k}"
                    tags[k] = tag
                    ops.append(R(DOT_IDX, tag))
            await b.run(ops)
            await b.finish()
            for k, tag in tags.items():
                want = d2 if k >= g + 6 else (d1 if k >= 6 else prev)
                got = b.results[tag]
                which = "second launch (t0+g)" if want == d2 else ("first launch (t0)" if want == d1 else "previous")
                assert got == want, (f"gap {g} trial {trial}: DOT read at t0+{k} = {got:#x}, want {want:#x} "
                                     f"({which}; prev {prev:#x}, first {d1:#x}, second {d2:#x})")
            if g == 2:  # the plan check's case: later launch at t0+2 in flight
                got = [b.results[tags[k]] for k in (5, 6, 7, 8)]
                assert got == [prev, d1, d1, d2], (f"launches at t0 and t0+2: DOT at t0+5..t0+8 = "
                                                  f"{[hex(v) for v in got]}, want {[hex(v) for v in (prev, d1, d1, d2)]}")
    # CLEAR does not change DOT
    a = rand_word(rng)
    x = distinct_pair(rng, a, 0, 1)[0]
    await b.run([W(A_IDX, a), W(B_IDX, x)] + [N()] * 6 + [W(CLEAR_IDX, M64), R(DOT_IDX, "after_clear")])
    await b.finish()
    assert b.results["after_clear"] == dot_of(a, x), "DOT changed by CLEAR"


@cocotb.test()
async def test_dot_latest__random(dut):
    """10,000 edges of B writes, A writes, CLEARs and DOT reads at random spacing."""
    b = await new_bench(dut, "dot_rand")
    rng = b.rng
    ops = []
    for _ in range(10000):
        r = rng.random()
        if r < 0.3:
            ops.append(W(B_IDX, rand_word(rng)))
        elif r < 0.4:
            ops.append(W(A_IDX, rand_word(rng)))
        elif r < 0.42:
            ops.append(W(CLEAR_IDX, 0))
        else:
            ops.append(R(DOT_IDX))
    await b.run(ops + [R(DOT_IDX)] * 8)
    await b.finish()


# ---------------------------------------------------------------------------------------------------- STATUS
@cocotb.test()
async def test_status__lone(dut):
    """A lone launch: STATUS 0 at t0-1, 1 at t0+1..t0+5, 0 from t0+6; DOT/ACC/COUNT final when it falls."""
    b = await new_bench(dut, "st_lone")
    rng = b.rng
    await b.run([W(CLEAR_IDX, 0)])
    for trial in range(8):
        a, x = rand_word(rng), rand_word(rng)
        ops = [W(A_IDX, a), N(), N(), N(), N(), N(), R(STATUS_IDX, f"{trial}_m1"), W(B_IDX, x)]
        ops += [R(STATUS_IDX, f"{trial}_{k}") for k in range(1, 7)]
        ops += [R(DOT_IDX, f"{trial}_dot"), R(ACC_IDX), R(COUNT_IDX, f"{trial}_cnt"), R(STATUS_IDX, f"{trial}_9")]
        await b.run(ops)
        await b.finish()
        seq = [b.results[f"{trial}_{k}"] for k in ("m1", 1, 2, 3, 4, 5, 6, 9)]
        assert seq == [0, 1, 1, 1, 1, 1, 0, 0], (f"trial {trial}: STATUS at t0-1, t0+1..t0+6, t0+10 = {seq}, "
                                                 f"want [0, 1, 1, 1, 1, 1, 0, 0] (R-7)")
        assert b.results[f"{trial}_dot"] == dot_of(a, x)
        assert b.results[f"{trial}_cnt"] == trial + 1


@cocotb.test()
async def test_status__overlap(dut):
    """Two launches at gaps 1..7, back-to-back runs, a CLEAR-cancelled launch, a reset in flight."""
    b = await new_bench(dut, "st_overlap")
    rng = b.rng
    ops = []
    for g in range(1, 8):
        ops += [W(A_IDX, rand_word(rng)), N(), N(), N(), N(), N(), W(B_IDX, rand_word(rng))]
        ops += [W(B_IDX, rand_word(rng)) if k == g else R(STATUS_IDX) for k in range(1, g + 9)]
    for n in (2, 5, 20):
        ops += [W(B_IDX, rand_word(rng)) for _ in range(n)] + [R(STATUS_IDX)] * 8
    # a launch cancelled by CLEAR still counts as in the pipeline
    ops += [W(B_IDX, rand_word(rng)), W(CLEAR_IDX, 0)] + [R(STATUS_IDX)] * 6 + [R(DOT_IDX), R(COUNT_IDX)]
    # reset with launches in flight: STATUS 0 after the release, then 1 for a new launch
    ops += [W(B_IDX, rand_word(rng)), W(B_IDX, rand_word(rng)), RST(), RST()]
    ops += [R(STATUS_IDX)] * 3 + [W(B_IDX, rand_word(rng))] + [R(STATUS_IDX)] * 7 + [R(COUNT_IDX)]
    await b.run(ops)
    await b.finish()


@cocotb.test()
async def test_status__random(dut):
    """10,000 edges of launches and STATUS reads (and ACC/COUNT) at random spacing."""
    b = await new_bench(dut, "st_rand")
    rng = b.rng
    ops = []
    for _ in range(10000):
        r = rng.random()
        if r < 0.15:
            ops.append(W(B_IDX, rand_word(rng)))
        elif r < 0.2:
            ops.append(W(A_IDX, rand_word(rng)))
        elif r < 0.21:
            ops.append(W(CLEAR_IDX, 0))
        elif r < 0.75:
            ops.append(R(STATUS_IDX))
        else:
            ops.append(R(rng.choice([ACC_IDX, COUNT_IDX, DOT_IDX])))
    await b.run(ops + [R(STATUS_IDX)] * 8)
    await b.finish()


# ---------------------------------------------------------------------------------------------------- BUS
def bus_done(b):
    assert b.latencies == {1}, f"read latencies seen {sorted(b.latencies)}, want only 1 (R-1)"
    METRICS["read_latency_cycles"] = 1


@cocotb.test()
async def test_bus__reset_values(dut):
    """After a reset with garbage on its edges every register and unmapped index reads 0; then behaviour."""
    b = await new_bench(dut, "bus_reset", strict=True, reset_edges=6)
    rng = b.rng
    ops = [R(i) for i in ALL_REGS] + [R(i) for i in UNMAPPED] + [R(rng.getrandbits(18)) for _ in range(20)]
    a, x = rand_word(rng), rand_word(rng)
    ops += [W(A_IDX, a), R(A_IDX, "a"), W(B_IDX, x), R(B_IDX, "b"), R(STATUS_IDX, "busy")]
    ops += [N()] * 4 + [R(DOT_IDX, "dot"), R(ACC_IDX, "acc"), R(COUNT_IDX, "cnt"), R(STATUS_IDX, "st"),
                        R(CLEAR_IDX)]
    # a second reset after state was made: all 0 again
    ops += [RST(), RST()] + [R(i) for i in ALL_REGS] + [R(7)]
    ops += [W(B_IDX, x), N(), N(), N(), N(), N(), R(DOT_IDX, "dot2"), R(COUNT_IDX, "cnt2")]
    await b.run(ops)
    await b.finish()
    d = dot_of(a, x)
    assert (b.results["a"], b.results["b"], b.results["busy"]) == (a, x, 1)
    assert (b.results["dot"], b.results["acc"], b.results["cnt"], b.results["st"]) == (d, d, 1, 0)
    assert (b.results["dot2"], b.results["cnt2"]) == (0, 1), "after the second reset A is 0, so DOT 0, COUNT 1"
    bus_done(b)


@cocotb.test()
async def test_bus__readback(dut):
    """A and B read back the 64 bits last written, at zero gap and later."""
    b = await new_bench(dut, "bus_readback", strict=True)
    rng = b.rng
    special = [0, M64, 1 << 63, (1 << 63) - 1, 0x8080808080808080, 0x7F7F7F7F7F7F7F7F, 0x0123456789ABCDEF,
               0xAAAAAAAAAAAAAAAA, 0x5555555555555555, 1]
    ops = []
    for v in special:
        ops += [W(A_IDX, v), R(A_IDX), W(B_IDX, v ^ M64), R(B_IDX), R(A_IDX)]
    for _ in range(3000):
        r = rng.random()
        if r < 0.25:
            ops.append(W(A_IDX, rng.getrandbits(64)))
        elif r < 0.45:
            ops.append(W(B_IDX, rng.getrandbits(64)))
        elif r < 0.9:
            ops.append(R(rng.choice([A_IDX, B_IDX])))
        elif r < 0.95:
            ops.append(R(rng.choice([CLEAR_IDX, STATUS_IDX, COUNT_IDX] + UNMAPPED)))
        else:
            ops.append(N())
    await b.run(ops)
    await b.finish()
    bus_done(b)


@cocotb.test()
async def test_bus__ignored_writes(dut):
    """Writes to DOT, ACC, COUNT, STATUS and unmapped indices (aliases of A, B, CLEAR among them) change nothing."""
    b = await new_bench(dut, "bus_ignored", strict=True)
    rng = b.rng
    ops = [W(A_IDX, rand_word(rng)), W(B_IDX, rand_word(rng)), W(B_IDX, rand_word(rng)), W(B_IDX, rand_word(rng))]
    ops += [N()] * 6
    targets = [DOT_IDX, ACC_IDX, COUNT_IDX, STATUS_IDX] + UNMAPPED
    for bit in range(3, 18):
        targets += [(1 << bit) | i for i in range(7)]
    rng.shuffle(targets)
    for i, t in enumerate(targets):
        ops.append(W(t, rng.getrandbits(64)))
        if i % 3 == 2:
            ops += [R(rng.choice(ALL_REGS)), R(rng.choice(targets))]
    ops += [R(i) for i in ALL_REGS] + [R(t) for t in targets[:40]]
    await b.run(ops)
    await b.finish()
    assert b.model.count == 3 and b.model.acc != 0
    bus_done(b)


@cocotb.test()
async def test_bus__latency_order(dut):
    """Reads on consecutive edges of every register, while launches are in flight: one rvalid each, in order."""
    b = await new_bench(dut, "bus_order", strict=True)
    rng = b.rng
    ops = []
    for _ in range(40):
        ops += [W(A_IDX, rand_word(rng)), W(B_IDX, rand_word(rng)), W(B_IDX, rand_word(rng))]
        ops += [R(rng.choice(ALL_REGS + [7, 0x3FFFF])) for _ in range(rng.randint(1, 20))]
        if rng.random() < 0.3:
            ops.append(W(CLEAR_IDX, 0))
    ops += [R(i % 7) for i in range(500)]
    await b.run(ops)
    await b.finish()
    bus_done(b)


@cocotb.test()
async def test_bus__reset_inflight(dut):
    """A read sampled at e-1 is answered at e with rst_n low at e; rvalid 0 after reset edges; nothing lands."""
    b = await new_bench(dut, "bus_rst", strict=True)
    rng = b.rng
    for k in range(14):
        reg = [A_IDX, B_IDX, DOT_IDX, ACC_IDX, COUNT_IDX, STATUS_IDX, A_IDX][k % 7]
        ops = [W(A_IDX, rand_word(rng)), W(B_IDX, rand_word(rng)), N(), N(), N(), N(), N(), N()]
        ops += [W(B_IDX, rand_word(rng)) for _ in range(k % 4)]
        ops += [R(reg, f"inflight{k}")] + [RST()] * (1 + k % 3)
        ops += after_reset_checks(10) + [R(A_IDX), R(B_IDX)]
        ops += [W(B_IDX, rand_word(rng)), R(STATUS_IDX, f"busy{k}"), N()]
        await b.run(ops)
        assert f"inflight{k}" in b.results, (f"round {k}: the read of register {reg} sampled at the edge before the "
                                             f"reset was not answered at the reset edge (R-11)")
        assert b.results[f"busy{k}"] == 1
    await b.finish()
    bus_done(b)
