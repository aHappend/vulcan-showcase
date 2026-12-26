"""cocotb tests of sync_fifo (top), through its ports only.

One test per requirement of the contract: test_fifo_order, test_underflow, test_overflow, test_level,
test_status_bits, test_clear, test_back_to_back, test_random, test_regmap. Every read of every test is compared,
all 64 bits, with the Python model (fifo_model.py) at the edge the read was sampled, and answered exactly 3 edges
later (fifo_bus.py). See notes/test-plan.md.
"""
import random

import cocotb

from fifo_bus import Bus
from fifo_model import (AE, AF, CLEAR, DEPTH, LEVEL, MASK64, POP, PUSH, STATUS, ST_AE, ST_AF, ST_EMPTY,
                        ST_FULL, ST_OF, ST_UF)

TOP = "sync_fifo"
METRICS = {}

EDGE_THR = [0, 1, 2, 510, 511, 512, 513, 1023, 1024, MASK64, 0x1_0000_0005]


async def setup(dut, seed):
    bus = Bus(dut, seed=seed ^ 0xB05)
    await bus.start()
    return bus, random.Random(seed)


def distinct_words(rng, n, seen=None):
    seen = set() if seen is None else seen
    out = []
    while len(out) < n:
        w = rng.getrandbits(64)
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


async def fill(bus, rng, n, gaps=0):
    words = distinct_words(rng, n)
    for w in words:
        await bus.push(w)
        if gaps:
            await bus.idle(rng.randint(0, gaps))
    return words


async def drain(bus, rng=None, gaps=0, note=""):
    while bus.m.level:
        await bus.pop(expect=bus.m.q[0], note=note)
        if gaps:
            await bus.idle(rng.randint(0, gaps))


# ---------------------------------------------------------------------------------------------- FIFO_ORDER
@cocotb.test()
async def test_fifo_order(dut):
    """Words come out in push order, all 64 bits, and the FIFO holds exactly 512."""
    bus, rng = await setup(dut, 101)
    words = [0, MASK64, 0xAAAA_AAAA_AAAA_AAAA, 0x5555_5555_5555_5555]
    words += [1 << i for i in range(64)] + [MASK64 ^ (1 << i) for i in range(64)]
    seen = set(words)
    words += distinct_words(rng, DEPTH - len(words), seen)
    assert len(words) == DEPTH and len(set(words)) == DEPTH

    await bus.rd(LEVEL, expect=0)
    for i, w in enumerate(words):
        await bus.push(w, note=f"push #{i}")
        if rng.random() < 0.3:
            await bus.idle(rng.randint(1, 3))
        if i in (0, 1, 255, 510):
            await bus.rd(LEVEL, expect=i + 1)
    await bus.rd(LEVEL, expect=512, note="after 512 pushes")
    await bus.rd(STATUS, expect=ST_FULL | ST_AF)
    await bus.push(0x0123_4567_89AB_CDEF, note="513th push: dropped")
    await bus.rd(LEVEL, expect=512, note="the FIFO holds exactly 512")
    for i, w in enumerate(words):
        await bus.pop(expect=w, note=f"pop #{i} of the first 512")
        if rng.random() < 0.3:
            await bus.idle(rng.randint(1, 3))
    await bus.pop(expect=0, note="513th pop: empty, the dropped 513th word is not there")
    await bus.rd(LEVEL, expect=0)

    # random pushes and pops: the pointers wrap many times; every pop's word explicitly expected
    ref = []
    for seg in range(8):
        p_push = 0.8 if seg % 2 == 0 else 0.25
        for _ in range(500):
            if rng.random() < p_push:
                w = rng.getrandbits(64)
                await bus.push(w)
                if len(ref) < DEPTH:
                    ref.append(w)
            else:
                await bus.pop(expect=ref.pop(0) if ref else 0, note="random push/pop")
            if rng.random() < 0.2:
                await bus.idle(rng.randint(1, 2))
    await drain(bus)

    # exactly 512 from three other pointer offsets
    for shift in (1, 254, 256):
        for _ in range(shift):
            w = rng.getrandbits(64)
            await bus.push(w)
            await bus.pop(expect=w)
        ws = await fill(bus, rng, DEPTH)
        await bus.rd(LEVEL, expect=512, note=f"full after shift {shift}")
        await bus.push(rng.getrandbits(64), note="dropped push")
        await bus.rd(LEVEL, expect=512)
        for i, w in enumerate(ws):
            await bus.pop(expect=w, note=f"pop #{i} after shift {shift}")
        await bus.pop(expect=0)
    await bus.finish()


# ---------------------------------------------------------------------------------------------- UNDERFLOW
@cocotb.test()
async def test_underflow(dut):
    """POP on empty returns 0, removes nothing, sets sticky UNDERFLOW until CLEAR."""
    bus, rng = await setup(dut, 202)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE)
    await bus.pop(expect=0, note="POP on empty after reset")
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF, note="UNDERFLOW set")
    await bus.rd(LEVEL, expect=0)
    for _ in range(3):
        await bus.pop(expect=0)
    await bus.rd(LEVEL, expect=0, note="empty pops remove nothing")

    a, b, c, dd = distinct_words(rng, 4)
    await bus.push(a)
    await bus.rd(STATUS, expect=ST_UF, note="UNDERFLOW stays through a push")
    await bus.rd(LEVEL, expect=1)
    await bus.pop(expect=a)
    await bus.pop(expect=0)
    await bus.pop(expect=0)
    await bus.push(b)
    await bus.push(c)
    await bus.rd(LEVEL, expect=2, note="empty pops removed nothing")
    await bus.pop(expect=b)
    await bus.pop(expect=c)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF, note="UNDERFLOW stays through pops")
    for _ in range(5):
        await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF, note="reading STATUS clears nothing")
    # a write to POP is ignored
    await bus.push(dd)
    for _ in range(3):
        await bus.wr(POP, rng.getrandbits(64))
    await bus.rd(LEVEL, expect=1, note="writes to POP pop nothing")
    await bus.pop(expect=dd)

    # through full and a full drain; the empty pop after it must read 0, not the stale RAM word at the pointer
    ws = await fill(bus, rng, DEPTH, gaps=1)
    await bus.rd(STATUS, expect=ST_FULL | ST_AF | ST_UF, note="UNDERFLOW stays at full")
    for w in ws:
        await bus.pop(expect=w)
    await bus.pop(expect=0, note="empty pop after a full drain (stale RAM)")
    await bus.pop(expect=0)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF)

    await bus.wr(CLEAR, rng.getrandbits(64))
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE, note="CLEAR clears UNDERFLOW")
    await bus.idle(3)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE)
    await bus.pop(expect=0)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF, note="UNDERFLOW set again")
    # underflow at non-default thresholds, with words in between
    await bus.wr(AE, 3)
    await bus.wr(AF, 2)
    ws = await fill(bus, rng, 2)
    await bus.rd(STATUS, expect=ST_AE | ST_AF | ST_UF)
    await bus.pop(expect=ws[0])
    await bus.pop(expect=ws[1])
    await bus.pop(expect=0)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF)
    await bus.wr(CLEAR, 0)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE)
    await bus.finish()


# ---------------------------------------------------------------------------------------------- OVERFLOW
@cocotb.test()
async def test_overflow(dut):
    """PUSH on full is dropped (the 512 words unchanged), sets sticky OVERFLOW until CLEAR."""
    bus, rng = await setup(dut, 303)
    ws = await fill(bus, rng, DEPTH, gaps=1)
    await bus.rd(STATUS, expect=ST_FULL | ST_AF, note="full, no OVERFLOW yet")
    x, y, z, wv, v = distinct_words(rng, 5)
    await bus.push(x, note="push on full: dropped")
    await bus.rd(STATUS, expect=ST_FULL | ST_AF | ST_OF, note="OVERFLOW set")
    await bus.rd(LEVEL, expect=512)
    await bus.push(y)
    await bus.push(z)
    await bus.push(MASK64)
    await bus.push(0)
    await bus.rd(LEVEL, expect=512, note="dropped pushes back to back")
    for _ in range(4):
        await bus.rd(STATUS, expect=ST_FULL | ST_AF | ST_OF, note="reading STATUS clears nothing")
    await bus.pop(expect=ws[0], note="head unchanged by the dropped pushes")
    await bus.rd(LEVEL, expect=511)
    await bus.rd(STATUS, expect=ST_OF, note="OVERFLOW stays through a pop")
    await bus.push(wv, note="push after a pop from full: accepted")
    await bus.rd(LEVEL, expect=512)
    await bus.push(v, note="dropped")
    ws = ws[1:] + [wv]
    for i, w in enumerate(ws):
        await bus.pop(expect=w, note=f"drain #{i} after overflow")
        if rng.random() < 0.2:
            await bus.idle(1)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_OF, note="OVERFLOW stays to empty")
    await bus.pop(expect=0)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF | ST_OF)
    ws = await fill(bus, rng, 10)
    for w in ws:
        await bus.pop(expect=w)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF | ST_OF, note="OVERFLOW stays through pushes and pops")

    await bus.wr(CLEAR, MASK64)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE, note="CLEAR clears OVERFLOW")
    # refill to exactly 512 after the overflow: no spurious OVERFLOW at 512
    ws = await fill(bus, rng, DEPTH)
    await bus.rd(STATUS, expect=ST_FULL | ST_AF, note="512 pushes after CLEAR: no OVERFLOW")
    await bus.push(rng.getrandbits(64))
    await bus.rd(STATUS, expect=ST_FULL | ST_AF | ST_OF)
    # back-to-back drops at full then a drain
    for _ in range(20):
        await bus.push(rng.getrandbits(64))
    for w in ws:
        await bus.pop(expect=w)
    await bus.pop(expect=0)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF | ST_OF)
    await bus.wr(CLEAR, 0)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE)
    await bus.finish()


# ---------------------------------------------------------------------------------------------- LEVEL
@cocotb.test()
async def test_level(dut):
    """LEVEL after every push, pop, dropped push, empty pop and CLEAR, at every level 0..512."""
    bus, rng = await setup(dut, 404)
    await bus.rd(LEVEL, expect=0)
    for n in range(1, DEPTH + 1):
        await bus.push(rng.getrandbits(64))
        if n % 3 == 0:
            await bus.idle(rng.randint(1, 2))
        await bus.rd(LEVEL, expect=n, note=f"after push {n}")
    await bus.push(rng.getrandbits(64))
    await bus.rd(LEVEL, expect=512, note="after a dropped push")
    for n in range(DEPTH - 1, -1, -1):
        await bus.pop(expect=bus.m.q[0])
        if n % 3 == 0:
            await bus.idle(rng.randint(1, 2))
        await bus.rd(LEVEL, expect=n, note=f"after a pop to {n}")
    await bus.pop(expect=0)
    await bus.rd(LEVEL, expect=0, note="after an empty pop")
    for k in (1, 2, rng.randint(3, 509), 510, 511, 512):
        await fill(bus, rng, k)
        await bus.rd(LEVEL, expect=k)
        await bus.wr(CLEAR, rng.getrandbits(64))
        await bus.rd(LEVEL, expect=0, note=f"after CLEAR from {k}")
    # every kind of access, LEVEL read after each
    for i in range(3000):
        p = 0.65 if (i // 600) % 2 == 0 else 0.3
        r = rng.random()
        if r < 0.01:
            await bus.wr(CLEAR, rng.getrandbits(64))
        elif r < p:
            await bus.push(rng.getrandbits(64))
        else:
            await bus.pop()
        if rng.random() < 0.5:
            await bus.idle(rng.randint(1, 2))
        await bus.rd(LEVEL, expect=bus.m.level)
    await bus.finish()


# ---------------------------------------------------------------------------------------------- STATUS_BITS
@cocotb.test()
async def test_status_bits(dut):
    """empty / full / almost_empty / almost_full at every level for edge and random thresholds; AE/AF readback."""
    bus, rng = await setup(dut, 505)
    # readback: bits [9:0] of what was written
    vals = EDGE_THR + [rng.getrandbits(64) for _ in range(6)] + [rng.randrange(1024) for _ in range(4)]
    for v in vals:
        await bus.wr(AE, v)
        await bus.rd(AE, expect=v & 0x3FF, note=f"AE written {v:#x}")
        await bus.wr(AF, v ^ 0x155)
        await bus.rd(AF, expect=(v ^ 0x155) & 0x3FF, note=f"AF written {v ^ 0x155:#x}")
        await bus.idle(2)
        await bus.rd(AE, expect=v & 0x3FF)
        await bus.rd(AF, expect=(v ^ 0x155) & 0x3FF)

    # full level sweeps, one per (AE, AF) pair
    ae_list = EDGE_THR + [rng.randrange(1, 512) for _ in range(5)]
    af_list = EDGE_THR[:] + [rng.randrange(1, 512) for _ in range(5)]
    rng.shuffle(af_list)
    for ae, af in zip(ae_list, af_list):
        await bus.wr(CLEAR, 0)
        await bus.wr(AE, ae)
        await bus.wr(AF, af)
        await bus.rd(AE, expect=ae & 0x3FF)
        await bus.rd(AF, expect=af & 0x3FF)
        nt = f"AE {ae & 0x3FF} AF {af & 0x3FF}"
        await bus.rd(STATUS, note=nt)
        for n in range(1, DEPTH + 1):
            await bus.push(rng.getrandbits(64))
            await bus.rd(STATUS, note=nt)
        await bus.push(rng.getrandbits(64))
        await bus.rd(STATUS, note=nt + " dropped push")
        while bus.m.level:
            await bus.pop()
            await bus.rd(STATUS, note=nt)
        await bus.pop()
        await bus.rd(STATUS, note=nt + " empty pop")

    # threshold sweeps at fixed levels: written at t, STATUS at t+1
    for lv in (0, 1, 2, 5, 255, 510, 511, 512):
        await bus.wr(CLEAR, 0)
        await fill(bus, rng, lv)
        thr = sorted({t for t in (lv - 1, lv, lv + 1, 0, 1023) if 0 <= t <= 1023})
        for t in thr:
            await bus.wr(AE, t)
            await bus.rd(STATUS, note=f"level {lv} AE {t}")
            await bus.wr(AF, t)
            await bus.rd(STATUS, note=f"level {lv} AF {t}")
        # explicit, independent of the model's formula
        await bus.wr(AE, lv)
        await bus.wr(AF, lv + 1)
        exp = (ST_EMPTY if lv == 0 else 0) | (ST_FULL if lv == DEPTH else 0) | ST_AE
        await bus.rd(STATUS, expect=exp, note=f"level {lv}: AE = level sets almost_empty, AF = level+1 not full")
        await bus.wr(AE, max(lv - 1, 0) if lv else 0)
        await bus.wr(AF, lv)
        exp = (ST_EMPTY if lv == 0 else 0) | (ST_FULL if lv == DEPTH else 0) | ST_AF | (ST_AE if lv == 0 else 0)
        await bus.rd(STATUS, expect=exp, note=f"level {lv}: AE = level-1 clears almost_empty, AF = level sets it")
    await bus.finish()


# ---------------------------------------------------------------------------------------------- CLEAR
@cocotb.test()
async def test_clear(dut):
    """CLEAR from any level (full included), any data: empty, flags cleared, AE/AF kept, next POP underflows."""
    bus, rng = await setup(dut, 606)
    levels = [0, 1, 2, rng.randint(3, 254), 255, 510, 511, 512]
    datas = [0, MASK64, None]
    thr = [(7, 300), (0, 0), (600, 513), (1023, 1), (3, 512), (100, 0), (511, 511), (1, 2)]
    for i in range(24):
        lv = levels[i % 8]
        data = datas[i % 3]
        if data is None:
            data = rng.getrandbits(64)
        variant = (i // 8) % 3
        ae, af = thr[(i * 3) % 8]
        await bus.wr(AE, ae)
        await bus.wr(AF, af)
        if i % 2:
            await bus.pop(expect=0, note="set UNDERFLOW")
        if i % 4 in (1, 2) or lv == 512:
            await fill(bus, rng, DEPTH)
            await bus.push(rng.getrandbits(64), note="set OVERFLOW")
            for _ in range(DEPTH - lv):
                await bus.pop()
        else:
            await fill(bus, rng, lv)
        await bus.rd(LEVEL, expect=lv)
        await bus.rd(STATUS)
        # a read of CLEAR returns 0 and clears nothing
        await bus.rd(CLEAR, expect=0)
        await bus.rd(LEVEL, expect=lv, note="a read of CLEAR has no side effect")
        cleared = ST_EMPTY | ST_AE | (ST_AF if af == 0 else 0)
        nt = f"CLEAR data {data:#x} from level {lv}, AE {ae} AF {af}"
        await bus.wr(CLEAR, data)
        if variant == 0:
            await bus.rd(LEVEL, expect=0, note=nt)
            await bus.rd(STATUS, expect=cleared, note=nt)
            await bus.rd(AE, expect=ae, note=nt + ": AE kept")
            await bus.rd(AF, expect=af, note=nt + ": AF kept")
            await bus.pop(expect=0, note=nt + ": next POP underflows")
            await bus.rd(STATUS, expect=cleared | ST_UF, note=nt)
        elif variant == 1:
            w = rng.getrandbits(64)
            await bus.push(w, note="push at the edge after CLEAR")
            await bus.rd(LEVEL, expect=1, note=nt + ": push right after CLEAR accepted")
            await bus.pop(expect=w, note=nt + ": the word pushed right after CLEAR")
            await bus.pop(expect=0, note=nt)
            await bus.rd(STATUS, expect=cleared | ST_UF, note=nt)
        else:
            await bus.pop(expect=0, note=nt + ": CLEAR at t, POP at t+1")
            await bus.rd(STATUS, expect=cleared | ST_UF, note=nt)
            await bus.push(rng.getrandbits(64))
            await bus.wr(CLEAR, rng.getrandbits(64))
            await bus.pop(expect=0, note="PUSH t, CLEAR t+1, POP t+2 underflows")
            await bus.rd(AE, expect=ae)
            await bus.rd(AF, expect=af)
        await bus.wr(CLEAR, 0)

    # CLEAR from full, then the FIFO holds exactly 512 in order again
    await bus.wr(AE, 0)
    await bus.wr(AF, 512)
    await fill(bus, rng, 300)
    for _ in range(100):
        await bus.pop()
    await fill(bus, rng, 312)
    await bus.rd(LEVEL, expect=512)
    await bus.pop()                   # pending reads across a CLEAR keep their snapshot
    await bus.pop()
    await bus.wr(CLEAR, rng.getrandbits(64))
    await bus.rd(LEVEL, expect=0)
    ws = await fill(bus, rng, DEPTH)
    await bus.push(rng.getrandbits(64))
    await bus.rd(LEVEL, expect=512)
    await bus.rd(STATUS, expect=ST_FULL | ST_AF | ST_OF)
    for i, w in enumerate(ws):
        await bus.pop(expect=w, note=f"pop #{i} after CLEAR from full")
    await bus.pop(expect=0)
    await bus.finish()


# ---------------------------------------------------------------------------------------------- BACK_TO_BACK
@cocotb.test()
async def test_back_to_back(dut):
    """Every spec §4 case at one access per edge, no idle edge between accesses."""
    bus, rng = await setup(dut, 707)

    def P(w):
        return (0, 1, PUSH, w)

    def Q(expect=None):
        return (1, 0, POP, 0, expect)

    def RD(a, expect=None):
        return (1, 0, a, 0, expect)

    a, b = distinct_words(rng, 2)
    # push into empty at t, pop at t+1
    await bus.run([P(a), Q(a), RD(STATUS, ST_EMPTY | ST_AE), RD(LEVEL, 0)])
    # pop on empty at t, push at t+1: accepted
    await bus.run([Q(0), P(b), RD(LEVEL, 1), Q(b), RD(STATUS, ST_EMPTY | ST_AE | ST_UF)])
    await bus.run([(0, 1, CLEAR, 0)])
    # alternation at levels 0/1: push, pop, push, pop ...
    ops = []
    for w in distinct_words(rng, 100):
        ops += [P(w), Q(w)]
    ops += [RD(STATUS, ST_EMPTY | ST_AE)]
    await bus.run(ops)
    # pop, push alternation starting empty: every pop underflows... then sees the pushed word
    ops = [Q(0)]
    for w in distinct_words(rng, 100):
        ops += [P(w), Q(w)]
    ops += [Q(0), RD(LEVEL, 0)]
    await bus.run(ops)
    # pop of the last word at t, pop at t+1
    c = rng.getrandbits(64)
    await bus.run([P(c), RD(LEVEL, 1), Q(c), Q(0), RD(LEVEL, 0)])
    await bus.run([(0, 1, CLEAR, 0)])

    # 512 pushes back to back, then the full edge
    ws = distinct_words(rng, DEPTH)
    await bus.run([P(w) for w in ws])
    await bus.run([RD(LEVEL, 512), RD(STATUS, ST_FULL | ST_AF)])
    d, e2, f = distinct_words(rng, 3)
    # pop from full at t, push at t+1: accepted, no overflow
    await bus.run([Q(ws[0]), P(d), RD(LEVEL, 512), RD(STATUS, ST_FULL | ST_AF)])
    ref = ws[1:] + [d]
    # push to full at t (dropped), pop at t+1: the head, LEVEL 511
    await bus.run([P(e2), Q(ref[0]), RD(LEVEL, 511), RD(STATUS, ST_OF)])
    ref = ref[1:]
    # alternation at 511/512: push, pop, push, pop ...
    ops = []
    for w in distinct_words(rng, 100):
        ops += [P(w), Q(ref[0])]
        ref = ref[1:] + [w]
    await bus.run(ops)
    await bus.run([RD(LEVEL, 511)])
    # at 512: push (dropped), pop (the head), push (accepted), pop ... ; the model gives each expected word
    g = rng.getrandbits(64)
    await bus.run([P(g), RD(LEVEL, 512)])
    ops = []
    for w in distinct_words(rng, 100):
        ops += [P(w), Q()]
    await bus.run(ops)
    await bus.run([RD(LEVEL, 511), P(f), RD(LEVEL, 512)])
    # pipelined reads at every edge: 600 POPs back to back on a full FIFO (R-2 order)
    await bus.run([(0, 1, CLEAR, 0)])
    ws = distinct_words(rng, DEPTH)
    await bus.run([P(w) for w in ws])
    await bus.run([Q(w) for w in ws] + [Q(0)] * 88)
    await bus.run([RD(LEVEL, 0), RD(STATUS, ST_EMPTY | ST_AE | ST_UF)])
    # CLEAR at t, POP at t+1; PUSH t, CLEAR t+1, POP t+2
    h = rng.getrandbits(64)
    await bus.run([P(h), (0, 1, CLEAR, MASK64), Q(0), RD(STATUS, ST_EMPTY | ST_AE | ST_UF)])
    await bus.run([(0, 1, CLEAR, 0), Q(0), RD(LEVEL, 0), RD(STATUS, ST_EMPTY | ST_AE | ST_UF)])
    # AE / AF written at t, STATUS read at t+1
    ws = distinct_words(rng, 5)
    await bus.run([(0, 1, CLEAR, 0)] + [P(w) for w in ws])
    await bus.run([(0, 1, AE, 5), RD(STATUS, ST_AE), (0, 1, AE, 4), RD(STATUS, 0),
                   (0, 1, AF, 5), RD(STATUS, ST_AF), (0, 1, AF, 6), RD(STATUS, 0),
                   (0, 1, AE, 1023), (0, 1, AF, 0), RD(STATUS, ST_AE | ST_AF), RD(AE, 1023), RD(AF, 0)])
    await bus.run([(0, 1, AE, 0), (0, 1, AF, 512)] + [Q(w) for w in ws])
    # 6000 edges of random accesses at every edge
    ops = []
    for i in range(6000):
        r = rng.random()
        up = (i // 1000) % 2 == 0
        if r < (0.45 if up else 0.2):
            ops.append(P(rng.getrandbits(64)))
        elif r < 0.7:
            ops.append(Q())
        elif r < 0.8:
            ops.append(RD(LEVEL))
        elif r < 0.9:
            ops.append(RD(STATUS))
        elif r < 0.93:
            ops.append((0, 1, rng.choice((AE, AF)), rng.randrange(1024)))
        elif r < 0.96:
            ops.append(RD(rng.choice((AE, AF))))
        elif r < 0.965:
            ops.append((0, 1, CLEAR, rng.getrandbits(64)))
        else:
            ops.append(RD(rng.choice((LEVEL, STATUS))))
    await bus.run(ops)
    await bus.finish()


# ---------------------------------------------------------------------------------------------- RANDOM
@cocotb.test()
async def test_random(dut):
    """>= 100,000 random accesses of every register, back to back and with gaps, R-4 and resets included."""
    bus, rng = await setup(dut, 808)
    target = 110_000
    direction = 1
    seg = 0
    while bus.issued + bus.writes < target:
        gap_mode = seg % 3
        seg += 1
        for _ in range(2000):
            m = bus.m
            lv = m.level
            if lv == DEPTH and rng.random() < 0.04:
                direction = -1
            elif lv == 0 and rng.random() < 0.06:
                direction = 1
            elif direction != 0 and rng.random() < 0.0005:
                direction, balanced, resume = 0, 400, direction   # a bounded balanced stretch mid-level
            elif direction == 0:
                balanced -= 1
                if balanced <= 0:
                    direction = resume
            if direction == 1:
                p_push, p_pop = 0.5, 0.15
            elif direction == -1:
                p_push, p_pop = 0.15, 0.5
            else:
                p_push, p_pop = 0.32, 0.32
            r = rng.random()
            if r < p_push:
                await bus.push(rng.choice((rng.getrandbits(64), rng.getrandbits(64), 0, MASK64)))
            elif r < p_push + p_pop:
                await bus.pop()
            else:
                r = rng.random()
                if r < 0.30:
                    await bus.rd(LEVEL)
                elif r < 0.60:
                    await bus.rd(STATUS)
                elif r < 0.68:
                    t = rng.choice((lv - 1, lv, lv + 1, rng.randrange(1024), rng.choice(EDGE_THR)))
                    await bus.wr(rng.choice((AE, AF)), t & MASK64 if t >= 0 else 0)
                elif r < 0.74:
                    await bus.rd(rng.choice((AE, AF)))
                elif r < 0.75:
                    if direction != 1 and rng.random() < 0.2:   # rare: CLEAR would stop the fill short of full
                        await bus.wr(CLEAR, rng.getrandbits(64))
                    else:
                        await bus.rd(rng.choice((LEVEL, STATUS)))
                elif r < 0.80:
                    await bus.rd(rng.choice((PUSH, CLEAR, 7, rng.getrandbits(18), (1 << rng.randrange(3, 18)) |
                                             rng.randrange(7))))
                elif r < 0.85:
                    await bus.wr(rng.choice((POP, LEVEL, STATUS, 7, rng.getrandbits(18),
                                             (1 << rng.randrange(3, 18)) | rng.randrange(7))),
                                 rng.choice((rng.randrange(8), rng.getrandbits(64))))
                elif r < 0.95:
                    # R-4: read and write strobed at the same edge: the read alone
                    await bus.step(rd=1, wr=1, addr=rng.randrange(8), data=rng.getrandbits(64))
                else:
                    await bus.rd(rng.randrange(7))
            if gap_mode == 1:
                await bus.idle(rng.randint(0, 3))
            elif gap_mode == 2 and rng.random() < 0.08:
                await bus.idle(rng.randint(4, 20))
        if seg % 7 == 3:
            await bus.reset(rng.randint(1, 5))
    await bus.finish()
    c = bus.cov
    dut._log.info(f"test_random: accesses {bus.issued + bus.writes}, reads {bus.issued}, coverage {dict(c)}")
    assert bus.issued + bus.writes >= 100_000, f"only {bus.issued + bus.writes} accesses"
    for k, n in (("full_push", 50), ("empty_pop", 50), ("clear", 10), ("rw_same", 500), ("resets", 5),
                 ("at_full", 200)):
        assert c[k] >= n, f"coverage: {k} occurred {c[k]} times, want >= {n} (the stimulus missed a case)"


# ---------------------------------------------------------------------------------------------- REGMAP
@cocotb.test()
async def test_regmap(dut):
    """Reset values, unmapped and aliased indexes, writes to read-only indexes, reset with reads in flight."""
    bus, rng = await setup(dut, 909)
    # R-7 reset values, back to back
    await bus.run([(1, 0, LEVEL, 0, 0), (1, 0, STATUS, 0, ST_EMPTY | ST_AE), (1, 0, AE, 0, 0),
                   (1, 0, AF, 0, 512), (1, 0, PUSH, 0, 0), (1, 0, CLEAR, 0, 0), (1, 0, 7, 0, 0)])
    await bus.pop(expect=0, note="POP after reset underflows")
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE | ST_UF)

    # state that every alias would show: words held, AE/AF non-default, both flags set
    async def set_state():
        await bus.wr(CLEAR, 0)
        await bus.pop(expect=0)
        await fill(bus, rng, DEPTH)
        await bus.push(rng.getrandbits(64))
        for _ in range(DEPTH - 37):
            await bus.pop()
        await bus.wr(AE, 41)
        await bus.wr(AF, 30)

    async def check_state(note):
        await bus.rd(LEVEL, expect=37, note=note)
        await bus.rd(STATUS, expect=ST_AE | ST_AF | ST_UF | ST_OF, note=note)
        await bus.rd(AE, expect=41, note=note)
        await bus.rd(AF, expect=30, note=note)

    await set_state()
    await check_state("state set")
    head = bus.m.q[0]
    aliases = [(1 << b) | k for b in range(3, 18) for k in range(7)]
    unmapped = [7, 8, 9, 15, 16, 0x3FFFF, 0x10000, 0x20001, 0x00040] + aliases + \
        [rng.randrange(7, 1 << 18) for _ in range(40)]
    for a in unmapped:
        await bus.rd(a, expect=0, note=f"unmapped index {a:#x} reads 0")
    await check_state("after reads of every unmapped / aliased index")
    await bus.pop(expect=head, note="no alias read popped")

    # writes to read-only and unmapped indexes change nothing
    await set_state()
    head = bus.m.q[0]
    targets = [POP, LEVEL, STATUS, 7, 8, 0x3FFFF] + [(1 << b) | k for b in range(3, 18) for k in (0, 4, 5, 6)] + \
        [rng.randrange(7, 1 << 18) for _ in range(40)]
    for a in targets:
        for dta in (rng.randrange(8), 0x3FF, rng.getrandbits(64)):
            await bus.wr(a, dta, note=f"write {dta:#x} to {a:#x}")
    await check_state("after writes to read-only / unmapped / aliased indexes")
    for i in range(37):
        await bus.pop(expect=bus.m.q[0], note=f"word #{i} unchanged")
    await bus.pop(expect=0)

    # resets: reads in flight at e-4 (answered), e-3, e-2, e-1 (dropped); rvalid 0 at every reset edge;
    # garbage during reset, each kind of strobe at the last reset edge
    lasts = [(0, 1, PUSH, 5), (0, 1, CLEAR, 1), (0, 1, AE, 5), (0, 1, AF, 3), (1, 0, POP, 0), (1, 0, LEVEL, 0),
             (1, 1, POP, 2), (1, 1, PUSH, 7), (0, 1, PUSH, 0), (0, 1, AF, 0), (0, 0, 0, 0), (0, 1, AE, 0x3FF)]
    for i, last in enumerate(lasts):
        n = (1, 2, 5)[i % 3]
        await set_state()
        # make the pointers sit somewhere other than 0
        for _ in range(i * 37 % 200):
            await bus.push(bus.rng.getrandbits(64))
            await bus.pop()
        head = bus.m.q[0]
        await bus.run([(1, 0, POP, 0, head), (1, 0, POP, 0), (1, 0, POP, 0), (1, 0, LEVEL, 0)])
        await bus.reset(n, garbage=True, last=last)
        first = rng.getrandbits(64)
        if i % 2 == 0:
            # an access at the first edge after release is accepted
            await bus.push(first, note="push at the first edge after reset")
            await bus.rd(LEVEL, expect=1, note=f"reset #{i}: push at the first edge after release")
            await bus.rd(STATUS, expect=0)
            await bus.rd(AE, expect=0)
            await bus.rd(AF, expect=512)
            await bus.pop(expect=first)
            await bus.pop(expect=0)
        else:
            await bus.run([(1, 0, LEVEL, 0, 0), (1, 0, STATUS, 0, ST_EMPTY | ST_AE), (1, 0, AE, 0, 0),
                           (1, 0, AF, 0, 512), (1, 0, POP, 0, 0), (1, 0, STATUS, 0, ST_EMPTY | ST_AE | ST_UF)])
        # pointers consistent after reset: order and exactly 512
        ws = await fill(bus, rng, 20)
        for w in ws:
            await bus.pop(expect=w, note=f"after reset #{i}")
        if i % 4 == 3:
            ws = await fill(bus, rng, DEPTH)
            await bus.push(0)
            await bus.rd(LEVEL, expect=512)
            for w in ws:
                await bus.pop(expect=w, note=f"full after reset #{i}")
    # back-to-back reads straight into a reset, and a long reset with garbage
    await fill(bus, rng, 30)
    await bus.run([(1, 0, POP, 0)] * 10)
    await bus.reset(20, garbage=True)
    await bus.rd(LEVEL, expect=0)
    await bus.rd(STATUS, expect=ST_EMPTY | ST_AE)
    issued, answered, dropped = await bus.finish()
    lat = sorted(bus.latencies)
    assert lat == [3], f"read latencies seen {lat}, want only 3 (R-1)"
    assert dropped >= 3 * len(lasts), f"only {dropped} reads dropped by resets; the test meant to drop more"
    METRICS["read_latency_edges"] = 3
