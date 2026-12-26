"""FUNC: a start computes the exact signed dot product, sum(A) and the elements consumed, writes them as three
little-endian int64 at R (no other DDR byte changed), then sets STATUS.done. Through the ports of dotprod_role, with
the bench's model of both DIMM ports (tests/dotprod_bench.py)."""

from __future__ import annotations

import cocotb

from dotprod_bench import FLAT, HEAVY_DDR, PAGE, Bench, make_job, nbeats, vector_keys

TOP = "dotprod_role"
METRICS: dict = {}


async def run_all(b: Bench, jobs, limit=None) -> None:
    """Every other job takes its parameters through registers 32..35 (the board's path), the rest through the
    mailbox (STAGE_ADDR/STAGE_DATA)."""
    for i, job in enumerate(jobs):
        await b.run_job(job, via="alias" if i % 2 else "mailbox", limit=limit(job) if limit else None)


@cocotb.test()
async def test_func__tiny(dut):
    """N = 1 at the int16 extremes, N = 2..7; same and opposite DIMMs; the result on either DIMM."""
    b = Bench(dut, 101)
    await b.start()
    r = b.rng
    jobs = [
        make_job(r, "n1_min_min", 0x0001_0000, 0x0002_0000, 1, 0x0003_0000, -32768, -32768),
        make_job(r, "n1_max_min", 0x0001_1080, 0x0002_0100, 1, 0x0003_1000, 32767, -32768),
        make_job(r, "n1_max_max", 0x0004_0F80, 0x0005_1F80, 1, 0x0006_0080, 32767, 32767),
        make_job(r, "n1_m1_p1", 0x0007_1000, 0x0007_3000, 1, 0x0007_5F80, -1, 1),
    ]
    for i, n in enumerate((2, 3, 5, 7)):
        jobs.append(make_job(r, f"n{n}", 0x0100_0000 + i * 0x10000 + (i & 1) * PAGE,
                             0x0180_0000 + i * 0x10000 + (i >> 1) * PAGE + 0x80 * i, n,
                             0x01C0_0000 + i * 0x10000 + ((i + 1) & 1) * PAGE))
    await run_all(b, jobs)


@cocotb.test()
async def test_func__tails(dut):
    """Lengths that are not multiples of 64 (a beat) or of 2048 (a page), and the multiples beside them, with nonzero
    extremes past each vector's end."""
    b = Bench(dut, 202)
    await b.start()
    r = b.rng
    jobs = []
    for i, n in enumerate((63, 64, 65, 127, 129, 2047, 2048, 2049, 4095, 4097)):
        base = 0x1000_0000 + i * 0x0010_0000
        jobs.append(make_job(r, f"n{n}", base + (i % 3) * 0x380, base + 0x8_0000 + (i % 2) * PAGE + 0x100, n,
                             base + 0xF_0000 + (i % 2) * PAGE))
    await run_all(b, jobs)


@cocotb.test()
async def test_func__pages(dut):
    """Vectors crossing pages (and so DIMMs), starting in a page's last beat or mid-page; A and B whose pages start
    on the same DIMM (both A, both B) and on opposite DIMMs."""
    b = Bench(dut, 303)
    await b.start()
    r = b.rng
    jobs = [
        make_job(r, "n65_lastbeat", 0x2000_0F80, 0x2010_1F80, 65, 0x2020_0000),          # 2 beats: DIMM A then B
        make_job(r, "n3000_lastbeat", 0x2030_1F80, 0x2040_0F80, 3000, 0x2050_1000),     # 47 beats over 3 pages
        make_job(r, "n6000_sameA", 0x2100_0000, 0x2200_0000, 6000, 0x2300_0000),        # both start on DIMM A
        make_job(r, "n6000_sameB", 0x2400_1000, 0x2500_1800, 6000, 0x2600_0000),        # both start on DIMM B
        make_job(r, "n6000_opp", 0x2700_0000, 0x2800_1000, 6000, 0x2900_1080),          # A on DIMM A, B on DIMM B
        make_job(r, "n4500_opp_mid", 0x2A00_1A00, 0x2B00_0480, 4500, 0x2C00_0F80),      # mid-page starts
    ]
    await run_all(b, jobs)


@cocotb.test()
async def test_func__high(dut):
    """A vector and the result above 2 GiB flat (a crossing page there), one vector ending exactly at the 4 GiB top,
    a vector straddling flat 2 GiB, a vector in the last beat of DDR, the result in the top beat."""
    b = Bench(dut, 404)
    await b.start()
    r = b.rng
    n = 2500
    jobs = [
        make_job(r, "high_top", 0x9000_0F80, FLAT - 128 * nbeats(n), n, 0xC000_1F80),
        make_job(r, "a_last_beat", FLAT - 128, 0x0800_0000, 1, 0xFFFF_EF80),
        make_job(r, "straddle_2g", 0x7FFF_FC00, 0xE000_0000, 700, 0xF000_1000),   # 0x7FFFFC00..0x80000180
        make_job(r, "a_top_r_top", FLAT - 128 * nbeats(3000) - PAGE, 0xA000_1F00, 3000, FLAT - 128),
    ]
    await run_all(b, jobs)


@cocotb.test()
async def test_func__extremes(dut):
    """All -32768 x -32768 (dot past 2^32), all -32768 x 32767, A == B, the result beat right after A's last beat
    and right before B's first."""
    b = Bench(dut, 505)
    await b.start()
    r = b.rng
    jobs = [
        make_job(r, "allmin_1000", 0x3000_0000, 0x3100_1000, 1000, 0x3200_0000, -32768, -32768),
        make_job(r, "allmin_4133", 0x3300_0000, 0x3400_0000, 4133, 0x3500_1000, -32768, -32768),
        make_job(r, "min_max_777", 0x3600_0080, 0x3700_1000, 777, 0x3800_0000, -32768, 32767),
        make_job(r, "a_eq_b", 0x3900_0F00, 0x3900_0F00, 500, 0x3A00_0000, same=True),
    ]
    n = 1500
    a = 0x3B00_0000
    jobs.append(make_job(r, "r_after_a", a, 0x3C00_0000, n, a + 128 * nbeats(n)))
    bb = 0x3D00_1000
    jobs.append(make_job(r, "r_before_b", 0x3E00_0000, bb, n, bb - 128))
    await run_all(b, jobs)


@cocotb.test()
async def test_func__random(dut):
    """Random jobs back to back: N 1..3000, random aligned addresses anywhere in the 4 GiB, random int16 with
    extremes."""
    b = Bench(dut, 606)
    await b.start()
    r = b.rng
    slots = r.sample(range(1, 63), 24)               # 64 MiB slots, three per job, never overlapping
    jobs = []
    for i in range(8):
        n = r.choice([1, r.randint(1, 64), r.randint(65, 3000), r.randint(1, 3000)])
        addr = [(slots[3 * i + k] << 26) + (r.randrange(0, (1 << 26) - (1 << 20)) & ~127) for k in range(3)]
        jobs.append(make_job(r, f"random{i}_n{n}", addr[0], addr[1], n, addr[2]))
    await run_all(b, jobs)


@cocotb.test()
async def test_func__backpressure(dut):
    """Heavy back-pressure on both DIMM ports (ready 30%, data 40% of cycles, latency 50..300, long stalls)."""
    b = Bench(dut, 707, ddr_cfg=HEAVY_DDR)
    await b.start()
    r = b.rng
    jobs = [
        make_job(r, "bp_n1", 0x4000_0000, 0x4100_0000, 1, 0x4200_0000),
        make_job(r, "bp_n2049_same", 0x4300_0000, 0x4400_0000, 2049, 0x4500_0000),
        make_job(r, "bp_n3001_opp", 0x4600_0F80, 0x4700_1000, 3001, 0x4800_0000),
        make_job(r, "bp_allmin", 0x4900_1000, 0x4A00_1000, 1300, 0x4B00_0000, -32768, -32768),
    ]
    await run_all(b, jobs, limit=lambda job: 20000 + 300 * nbeats(job.N))


class FifoProbe:
    """A lower bound, from the ports alone, on the beats of vector V returned by DIMM d and not yet consumed: pair i
    is consumed only after beat i of A and of B have both been returned, so at most k = min(prefix of A returned,
    prefix of B returned) pairs are consumed, and V's FIFO on d holds at least returned(V, d) minus V's beats on d
    among its first k. Its peak shows a FIFO filled up to its credits (spec section 5: at least 512 beats)."""

    def __init__(self, job) -> None:
        nb = nbeats(job.N)
        ks = (vector_keys(job.A, job.N), vector_keys(job.B, job.N))
        self.where = {}
        for v in range(2):
            for i, k in enumerate(ks[v]):
                assert k not in self.where, "probe needs A and B apart"
                self.where[k] = (v, i)
        self.cum = []
        for v in range(2):
            rows = [[0] * (nb + 1) for _ in range(2)]
            for i, (d, _) in enumerate(ks[v]):
                for dd in range(2):
                    rows[dd][i + 1] = rows[dd][i] + (1 if dd == d else 0)
            self.cum.append(rows)
        self.dimm = [[d for d, _ in ks[v]] for v in range(2)]
        self.got = [bytearray(nb), bytearray(nb)]
        self.pref = [0, 0]
        self.ret = [[0, 0], [0, 0]]
        self.peak = [[0, 0], [0, 0]]
        self.nb = nb

    def __call__(self, key) -> None:
        w = self.where.get(key)
        if w is None:
            return
        v, i = w
        self.got[v][i] = 1
        self.ret[v][self.dimm[v][i]] += 1
        while self.pref[v] < self.nb and self.got[v][self.pref[v]]:
            self.pref[v] += 1
        k = min(self.pref)
        for vv in range(2):
            for d in range(2):
                occ = self.ret[vv][d] - self.cum[vv][d][k]
                if occ > self.peak[vv][d]:
                    self.peak[vv][d] = occ


FAST = {"p_ready": 1.0, "p_valid": 1.0, "lat_min": 8, "lat_max": 20, "p_stall": 0.0}
SLOW = {"p_ready": 0.5, "p_valid": 0.1, "lat_min": 100, "lat_max": 300, "p_stall": 0.0}
FULL_AT = 480     # a FIFO of >= 512 beats (spec section 5) filled to within its pipeline's slack


@cocotb.test()
async def test_func__fifo_full(dut):
    """More than 512 beats of each vector through one DIMM's FIFOs while the other DIMM returns data at a tenth of a
    beat a cycle: the fast DIMM's two FIFOs fill to their credits and wrap (N = 100,000: 1563 beats a vector, 782 on
    one DIMM). Same-DIMM placement with DIMM B slow, then opposite placement with DIMM A slow."""
    b = Bench(dut, 808)
    await b.start()
    r = b.rng
    n = 100_000
    cases = [
        ("fifo_same_slowB", 0x5000_0000, 0x5400_0000, 0x5800_0000, 0, [FAST, SLOW]),   # A, B start on DIMM A
        ("fifo_opp_slowA", 0x5C00_1000, 0x6000_0000, 0x6400_1000, 1, [SLOW, FAST]),    # A on B, B on A
    ]
    for i, (name, A, B, R, fast, pcfg) in enumerate(cases):
        job = make_job(r, name, A, B, n, R)
        b.ddr.pcfg = [{**b.ddr_cfg, **pcfg[0]}, {**b.ddr_cfg, **pcfg[1]}]
        probe = FifoProbe(job)
        b.ddr.on_return = probe
        await b.run_job(job, via="alias" if i % 2 else "mailbox", limit=40000 + 40 * nbeats(n))
        b.ddr.on_return = None
        pk = probe.peak
        b.dut._log.info(f"{name}: lower bound of beats held, [vector A, B][DIMM A, B] = {pk}")
        for v, vn in enumerate("AB"):
            assert pk[v][fast] >= FULL_AT, (
                f"{job}: vector {vn}'s beats from the fast DIMM {'AB'[fast]} never stood {FULL_AT} or more ahead of "
                f"consumption (peak lower bound {pk[v][fast]}): with the other DIMM at 0.1 beats a cycle the FIFO "
                f"should fill to its credits (>= 512 beats); the role stopped requesting early")
    b.ddr.pcfg = [dict(b.ddr_cfg), dict(b.ddr_cfg)]
