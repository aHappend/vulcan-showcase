# Builder's bench for uart_core: edge-exact checks against spec/architecture.md.
# Convention: the loop wakes at each falling edge; "edge" = number of rising
# edges so far, so values read there are those of period (edge, edge+1), and
# inputs set there are sampled at rising edge edge+1.
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

TOP = "uart_core"


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.edge = 0

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst_n.value = 0
        d.div.value = 16
        d.tx_push.value = 0
        d.tx_byte.value = 0
        d.tx_inject.value = 0
        d.rxd.value = 1
        d.rx_pop.value = 0
        d.cnt_clear.value = 0
        for _ in range(3):
            await FallingEdge(d.clk)
        d.rst_n.value = 1
        await FallingEdge(d.clk)
        self.edge = 0  # rising edges counted from here

    async def tick(self):
        await FallingEdge(self.dut.clk)
        self.edge += 1


def tx_expected(pushes, div_at, first_avail):
    """pushes: list of (p, byte, inj) accepted; div_at(edge) -> div value sampled
    at that edge. Returns list of (s, e, D, byte, inj)."""
    out = []
    a = first_avail
    for p, b, inj in pushes:
        s = max(a, p + 2)
        D = div_at(s)
        e = s + (11 if inj else 10) * D
        out.append((s, e, D, b, inj))
        a = e
    return out


def txd_at(chars, edge):
    """Expected txd in period (edge, edge+1)."""
    for s, e, D, b, inj in chars:
        if s <= edge < e:
            k = (edge - s) // D
            if k == 0:
                return 0
            if 1 <= k <= 8:
                return (b >> (k - 1)) & 1
            if k == 9:
                return 0 if inj else 1
            return 1
    return 1


@cocotb.test()
async def tx_waveform(dut):
    """T-1..T-6: random pushes (some back to back, some in the last edges of a
    character, injected bytes), txd/tx_level/tx_idle checked every period."""
    bn = Bench(dut)
    await bn.start()
    rng = random.Random(1)
    D = 16
    dut.div.value = D
    plan = {}  # edge at which push is sampled -> (byte, inj)
    p = 5
    for j in range(60):
        plan[p] = (rng.randrange(256), rng.random() < 0.2)
        gap = rng.choice([1, 1, 1, 2, 3, 10 * D - 2, 10 * D - 1, 10 * D, 10 * D + 1, 11 * D, 400])
        p += gap
    last = p + 30 * 11 * D
    pushes = sorted((pp, b, i) for pp, (b, i) in plan.items())
    chars = tx_expected(pushes, lambda e: D, 1)
    errors = 0
    while bn.edge < last:
        # values of period (edge, edge+1)
        e = bn.edge
        exp_txd = txd_at(chars, e)
        got = int(dut.txd.value)
        lvl_exp = sum(1 for (pp, _, _), c in zip(pushes, chars) if pp <= e < c[0])
        busy = any(c[0] <= e < c[1] for c in chars)
        idle_exp = int(lvl_exp == 0 and not busy)
        if got != exp_txd or int(dut.tx_level.value) != lvl_exp or int(dut.tx_idle.value) != idle_exp:
            errors += 1
            if errors < 10:
                dut._log.error(f"period ({e},{e+1}): txd {got} exp {exp_txd} level {int(dut.tx_level.value)} exp {lvl_exp} idle {int(dut.tx_idle.value)} exp {idle_exp}")
        nxt = e + 1
        if nxt in plan:
            b, i = plan[nxt]
            dut.tx_push.value = 1
            dut.tx_byte.value = b
            dut.tx_inject.value = int(i)
        else:
            dut.tx_push.value = 0
        await bn.tick()
    assert errors == 0, f"{errors} mismatching periods"
    assert int(dut.cnt_txdrop.value) == 0


@cocotb.test()
async def tx_full_example(dut):
    """T-1 example: DIV=868, 1030 back-to-back pushes from p0: 1025 accepted, 5 dropped."""
    bn = Bench(dut)
    await bn.start()
    dut.div.value = 868
    p0 = 3
    levels = {}
    while bn.edge < p0 + 1040:
        e = bn.edge
        levels[e] = int(dut.tx_level.value)
        nxt = e + 1
        dut.tx_push.value = int(p0 <= nxt < p0 + 1030)
        dut.tx_byte.value = nxt & 0xFF
        dut.tx_inject.value = 0
        await bn.tick()
    for k in range(0, 1031):
        exp = k if k <= 2 else k - 1
        exp = min(exp, 1024)
        got = levels[p0 + k - 1]
        assert got == exp, f"level in period (p0+{k}-1, p0+{k}) = {got}, want {exp}"
    assert int(dut.cnt_txdrop.value) == 5
    assert int(dut.tx_level.value) == 1024


@cocotb.test()
async def rx_timing_and_buffer(dut):
    """R-2..R-7, B-1..B-3: chars back to back, incl. stop=0; deliver at g+2,
    rx_idle edges, buffer contents, bypass on write to empty."""
    bn = Bench(dut)
    await bn.start()
    rng = random.Random(2)
    for D in (16, 17, 100):
        dut.div.value = D
        chars = [(rng.randrange(256), 1) for _ in range(6)] + [(0x55, 0)] + [(rng.randrange(256), 1) for _ in range(3)]
        t0 = bn.edge + 5
        # after a stop=0 char the line goes high for one bit before the next start (R-6)
        sched = []
        t = t0
        for b, stop in chars:
            bits = [0] + [(b >> i) & 1 for i in range(8)] + [stop]
            for k, v in enumerate(bits):
                sched.append((t + k * D, v))
            t += 10 * D
            if stop == 0:
                sched.append((t, 1))
                t += D
        end = t + 3 * D
        sched_d = dict(sched)
        # expected: start detect f = s+1 (first stage samples rxd driven in (s, s+1)... )
        # rxd driven in period (x, x+1) is sampled by stage 1 at edge x+1.
        exp_deliver = []
        t = t0
        for b, stop in chars:
            f = t + 1
            H = D // 2
            g = f + H + 9 * D
            exp_deliver.append((g + 2, b, stop))
            t += 10 * D + (D if stop == 0 else 0)
        level = 1
        got = []
        pops = []
        while bn.edge < end:
            e = bn.edge
            if int(dut.rx_valid.value):
                got.append((e, int(dut.rx_byte.value), int(dut.rx_stop_ok.value)))
            if e in sched_d:
                level = sched_d[e]
            dut.rxd.value = level
            await bn.tick()
        assert [x for x in got] == exp_deliver, f"D={D}: got {got}\nwant {exp_deliver}"
        assert int(dut.rx_level.value) == len(chars)
        # pop everything, one per edge, check rx_head order
        heads = []
        while int(dut.rx_level.value):
            heads.append(int(dut.rx_head.value))
            dut.rx_pop.value = 1
            await bn.tick()
        dut.rx_pop.value = 0
        await bn.tick()
        want = [((1 - s) << 8) | b for _, b, s in exp_deliver]
        assert heads == want, f"{heads} != {want}"
    assert int(dut.cnt_ferr.value) == 3


@cocotb.test()
async def rx_bypass(dut):
    """B-3 / §5: a byte written into the empty buffer is rx_head from period (g+3, g+4);
    a pop held high every edge pops it at g+4."""
    bn = Bench(dut)
    await bn.start()
    D = 16
    dut.div.value = D
    t0 = 5
    b = 0xA5
    bits = [0] + [(b >> i) & 1 for i in range(8)] + [1]
    sched = {t0 + k * D: v for k, v in enumerate(bits)}
    g = t0 + 1 + D // 2 + 9 * D
    lvl = 1
    seen = {}
    dut.rx_pop.value = 1
    while bn.edge < g + 8:
        e = bn.edge
        seen[e] = (int(dut.rx_level.value), int(dut.rx_head.value))
        if e in sched:
            lvl = sched[e]
        dut.rxd.value = lvl
        await bn.tick()
    assert seen[g + 2][0] == 0
    assert seen[g + 3] == (1, 0xA5), seen[g + 3]
    assert seen[g + 4][0] == 0


@cocotb.test()
async def rx_tolerance(dut):
    """RX_TOL: +-2% and +-1% bit length, back to back, D in 16, 100, 868."""
    bn = Bench(dut)
    await bn.start()
    rng = random.Random(3)
    for D in (16, 100, 868):
        dut.div.value = D
        for eps in (0.0, 0.01, -0.01, 0.02, -0.02):
            n = 12 if D < 868 else 4
            chars = [rng.randrange(256) for _ in range(n)]
            t0 = bn.edge + 3
            bl = D * (1 + eps)
            sched = {}
            for j, b in enumerate(chars):
                st = t0 + j * 10 * bl
                bits = [0] + [(b >> i) & 1 for i in range(8)] + [1]
                for k, v in enumerate(bits):
                    sched[int(round(st + k * bl))] = v
            end = int(t0 + n * 10 * bl) + 2 * D
            lvl = 1
            got = []
            while bn.edge < end:
                e = bn.edge
                if int(dut.rx_valid.value):
                    got.append((int(dut.rx_byte.value), int(dut.rx_stop_ok.value)))
                if e in sched:
                    lvl = sched[e]
                dut.rxd.value = lvl
                await bn.tick()
            assert got == [(b, 1) for b in chars], f"D={D} eps={eps}: {got} vs {chars}"
            # drain the buffer
            dut.rx_pop.value = 1
            while int(dut.rx_level.value):
                await bn.tick()
            dut.rx_pop.value = 0
            await bn.tick()
    assert int(dut.cnt_ferr.value) == 0
