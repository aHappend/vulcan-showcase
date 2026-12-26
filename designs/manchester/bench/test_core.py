"""Builder's bench for manchester_core (u_core): §4 transmitter cycle by cycle, §5 receiver against the
per-edge model with the §5.1 peer at +-5 %.  Proves nothing (bench/)."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

import model as M

TOP = "manchester_core"


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    dut.rst_n.value = 0
    dut.tx_start.value = 0
    dut.tx_div.value = 16
    dut.tx_len.value = 1
    dut.tx_byte.value = 0
    dut.rx_line.value = 0
    dut.rx_div.value = 16
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1


async def run_tx(dut, frames, rng):
    """frames: [(D, data, delay)]; checks every cycle's tx_line / tx_active / tx_half / tx_ready and the pops."""
    c = 0                       # outputs read at the falling edge after rising edge c
    await FallingEdge(dut.clk)
    q = list(frames)
    cur = None                  # dict of the frame in flight
    wait = q[0][2] if q else 0
    errors = 0
    done_frames = 0
    hold_start = 0
    while True:
        await FallingEdge(dut.clk)
        c += 1
        line = int(dut.tx_line.value)
        act = int(dut.tx_active.value)
        half = int(dut.tx_half.value)
        ready = int(dut.tx_ready.value)
        pop = int(dut.tx_pop.value)

        # expected outputs after edge c
        e_line, e_act, e_half, e_ready = 0, 0, None, 1
        if cur is not None:
            a, S, D, B = cur["a"], cur["S"], cur["D"], cur["B"]
            if S <= c < S + B * D:
                e_line, e_half = cur["cyc"][c - S]
                e_act = 1
            if a <= c <= S + (B + 3) * D - 3:
                e_ready = 0
            if c == S + (B + 3) * D - 2:
                assert cur["pops"] == len(cur["data"]), f"pops {cur['pops']} != N {len(cur['data'])}"
                done_frames += 1
        if (line, act, ready) != (e_line, e_act, e_ready) or (e_act and half != e_half):
            errors += 1
            if errors < 10:
                dut._log.error(f"c={c} got line={line} act={act} half={half} ready={ready} "
                               f"want {e_line} {e_act} {e_half} {e_ready}")

        # byte supply for the sample at edge c + 1
        if cur is not None and cur["j"] < len(cur["data"]) and c + 1 >= cur["valid_from"]:
            dut.tx_byte.value = cur["data"][cur["j"]]
        else:
            dut.tx_byte.value = rng.randrange(256)
        if pop:
            P = c + 1
            assert cur is not None and cur["j"] < len(cur["data"]), f"extra pop at {P}"
            if cur["j"] == 0:
                assert P >= cur["a"] + 4, f"P_0 = {P} < a + 4 = {cur['a'] + 4}"
            else:
                assert P >= cur["lastP"] + 8, f"P_{cur['j']} = {P} too close"
            cur["lastP"] = P
            cur["j"] += 1
            cur["pops"] += 1
            cur["valid_from"] = P + rng.randint(1, 4)

        # start the next frame
        if hold_start:
            hold_start -= 1
            if hold_start == 0:
                dut.tx_start.value = 0
        if q and ready and (cur is None or c >= cur["S"] + (cur["B"] + 3) * cur["D"] - 2):
            if wait > 0:
                wait -= 1
            else:
                D, data, _ = q.pop(0)
                dut.tx_start.value = 1
                dut.tx_div.value = D
                dut.tx_len.value = len(data)
                hold_start = rng.randint(1, 3)
                a = c + 1
                cur = dict(a=a, S=a + 1, D=D, B=8 * len(data) + 1, data=data, cyc=M.tx_cycles(data, D), j=0,
                           pops=0, valid_from=a + rng.randint(1, 4), lastP=0)
                wait = q[0][2] if q else 0
        elif not hold_start:
            # change the latched inputs while a frame runs: they must not matter
            if cur is not None and rng.random() < 0.01:
                dut.tx_div.value = rng.randint(16, 200)
                dut.tx_len.value = rng.randint(1, 1024)
        if not q and cur is not None and c > cur["S"] + (cur["B"] + 3) * cur["D"] + 5:
            break
    assert errors == 0, f"{errors} cycle mismatches"
    assert done_frames == len(frames)


@cocotb.test()
async def test_tx(dut):
    rng = random.Random(11)
    await setup(dut)
    frames = []
    for D in [16, 17, 18, 19, 31, 33, 100, 255, 1001]:
        for _ in range(3):
            frames.append((D, [rng.randrange(256) for _ in range(rng.randint(1, 12))], rng.choice([0, 0, 3])))
    frames.append((16, [rng.randrange(256) for _ in range(1024)], 0))
    frames.append((17, [rng.randrange(256) for _ in range(1024)], 0))
    frames.append((16, [0x00], 0))
    frames.append((16, [0xFF], 0))
    await run_tx(dut, frames, rng)


@cocotb.test()
async def test_tx_big_div(dut):
    rng = random.Random(12)
    await setup(dut)
    await run_tx(dut, [(65535, [0xA5], 0), (65534, [0x3C], 0)], rng)


async def run_rx(dut, x, D):
    """drive x(e) (sampled by u_core at edge e) and compare every output with the model, Lr = 1."""
    ev, frames, invalid = M.rx_run(x, D)
    rx = M.Rx()
    busy_exp = []
    for e, v in enumerate(x):
        _, _, end, _ = rx.edge(e, v, D)
        busy_exp.append(rx.fr or end is not None)
    dut.rx_div.value = D
    await FallingEdge(dut.clk)
    # at this falling edge set the value sampled at the next rising edge: call that edge e = 0
    got = {}
    errors = 0
    for c in range(len(x) + 3):
        if c < len(x):
            dut.rx_line.value = x[c]
        await FallingEdge(dut.clk)
        # outputs after edge c
        bv = int(dut.rx_byte_valid.value)
        inv = int(dut.rx_invalid.value)
        fe = int(dut.rx_frame_end.value)
        busy = int(dut.rx_busy.value)
        if bv or inv or fe:
            got[c] = (int(dut.rx_byte.value) if bv else None, inv,
                      (int(dut.rx_frame_len.value), int(dut.rx_frame_resid.value)) if fe else None)
        e = c - 1
        if 0 <= e < len(x) and busy != int(busy_exp[e]):
            errors += 1
            if errors < 5:
                dut._log.error(f"rx_busy at c={c}: {busy}, want {busy_exp[e]}")
    want = {e + 1: v for e, v in ev.items()}
    if got != want:
        ks = sorted(set(got) | set(want))
        bad = [k for k in ks if got.get(k) != want.get(k)][:8]
        for k in bad:
            dut._log.error(f"c={k}: got {got.get(k)} want {want.get(k)}")
        raise AssertionError("receiver outputs differ from the model")
    assert errors == 0
    return frames, invalid


@cocotb.test()
async def test_rx_tol(dut):
    rng = random.Random(21)
    await setup(dut)
    cases = []
    for D in [16, 17]:
        for eps in [-0.05, 0.0, 0.05]:
            fr = [[rng.randrange(256) for _ in range(1024)],
                  [rng.randrange(256) for _ in range(rng.randint(1, 4))],
                  [rng.randrange(256) for _ in range(rng.randint(1, 4))]]
            cases.append((D, eps, fr))
    for D in [18, 20, 23, 33, 64, 100, 257]:
        for _ in range(2):
            eps = rng.uniform(-0.05, 0.05)
            cases.append((D, eps, [[rng.randrange(256) for _ in range(rng.randint(1, 8))] for _ in range(3)]))
    for D, eps, fr in cases:
        x = M.peer_samples(fr, D, eps, rng.random())
        frames, invalid = await run_rx(dut, x, D)
        assert [f[0] for f in frames] == fr, f"D={D} eps={eps}: frames differ"
        assert all(f[1] == len(f[0]) and f[2] == 0 for f in frames)
        assert invalid == 0
        dut._log.info(f"D={D} eps={eps:+.4f}: {len(fr)} frames ok")


@cocotb.test()
async def test_rx_big_div(dut):
    rng = random.Random(22)
    await setup(dut)
    for eps in [-0.05, 0.0, 0.05]:
        fr = [[rng.randrange(256)]]
        x = M.peer_samples(fr, 65535, eps, rng.random())
        frames, invalid = await run_rx(dut, x, 65535)
        assert [f[0] for f in frames] == fr and invalid == 0


@cocotb.test()
async def test_rx_garbage(dut):
    """random lines (flipped loopback frames and noise): the RTL equals the model edge for edge."""
    rng = random.Random(23)
    await setup(dut)
    for t in range(40):
        D = rng.choice([16, 17, 18, 21, 40])
        N = rng.randint(1, 6)
        data = [rng.randrange(256) for _ in range(N)]
        flips = [(rng.random() < 0.7, rng.randrange(2 * (8 * N + 1) + 4)) for _ in range(8)]
        x = [0] * 3 + M.loop_samples(data, D, flips) + [0] * (3 * D)
        if t % 5 == 4:   # free noise
            x = [0] * 3 + [rng.random() < 0.5 for _ in range(rng.randint(50, 400))]
            x = [int(v) for v in x] + [0] * (3 * D)
        x += [0] * (4 * D)
        await run_rx(dut, x, D)
