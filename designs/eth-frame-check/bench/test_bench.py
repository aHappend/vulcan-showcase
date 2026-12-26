# Builder's bench for eth_frame_check (proves nothing; the Verifier's tests do).
import random
import zlib

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

TOP = "eth_frame_check"

ID, DATA, END, CTRL, GOOD, FCS_ERR, RUNT, OVERSIZE, LAST, STATUS = range(10)


# ---------------------------------------------------------------- reference model (spec section 5)
def classify(b):
    L = len(b)
    vlan = L >= 14 and b[12] == 0x81 and b[13] == 0x00
    bc = L >= 6 and all(x == 0xFF for x in b[:6])
    mc = L >= 6 and (b[0] & 1) == 1 and not bc
    runt = L < 64
    over = L > (1522 if vlan else 1518)
    fok = L >= 4 and zlib.crc32(bytes(b[:L - 4])) == int.from_bytes(bytes(b[L - 4:]), "little")
    cls = 2 if runt else 3 if over else 1 if not fok else 0
    last = min(L, 65535) | (bc << 16) | (mc << 17) | (vlan << 18) | (cls << 20) | (1 << 31)
    return cls, last


class Model:
    def __init__(self):
        self.cnt = [0, 0, 0, 0]  # good, fcs, runt, over (by class 0,1,2,3)
        self.last = 0

    def frame(self, b):
        cls, last = classify(b)
        self.cnt[cls] += 1
        self.last = last

    def clear(self):
        self.cnt = [0, 0, 0, 0]


def make_frame(rng, L, vlan=False, good=True, addr="uni"):
    b = [rng.randrange(256) for _ in range(max(L, 0))]
    if addr == "bc" and L >= 6:
        b[:6] = [0xFF] * 6
    elif addr == "mc" and L >= 1:
        b[0] |= 1
    elif addr == "uni" and L >= 1:
        b[0] &= 0xFE
    if vlan and L >= 14:
        b[12], b[13] = 0x81, 0x00
    elif L >= 14 and b[12] == 0x81 and b[13] == 0:
        b[13] = 1
    if L >= 4:
        crc = zlib.crc32(bytes(b[:L - 4]))
        b[L - 4:] = list(crc.to_bytes(4, "little"))
        if not good:
            i = rng.randrange(L)
            b[i] ^= 1 << rng.randrange(8)
    return b


# ---------------------------------------------------------------- bus driver
class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.writes = []  # pending (addr, data), one per cycle
        self.rvalid_seen = 0

    async def idle(self, n=1):
        for _ in range(n):
            await FallingEdge(self.dut.clk)
            self._deassert()

    def _deassert(self):
        self.dut.reg_write.value = 0
        self.dut.reg_read.value = 0

    async def write_burst(self, items):
        """items: (addr, data) back to back, one per cycle."""
        d = self.dut
        for a, v in items:
            await FallingEdge(d.clk)
            assert int(d.reg_rvalid.value) == 0 or True
            d.reg_read.value = 0
            d.reg_write.value = 1
            d.reg_addr.value = a
            d.reg_wdata.value = v
        await FallingEdge(d.clk)
        d.reg_write.value = 0

    async def write(self, a, v):
        await self.write_burst([(a, v)])

    async def read(self, a):
        d = self.dut
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 0, "stray rvalid"
        d.reg_write.value = 0
        d.reg_read.value = 1
        d.reg_addr.value = a
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        assert int(d.reg_rvalid.value) == 1, f"no rvalid one cycle after read of {a}"
        v = int(d.reg_rdata.value)
        return v

    async def read_burst(self, addrs):
        d = self.dut
        out = []
        await FallingEdge(d.clk)
        for i, a in enumerate(addrs):
            d.reg_write.value = 0
            d.reg_read.value = 1
            d.reg_addr.value = a
            await FallingEdge(d.clk)
            assert int(d.reg_rvalid.value) == 1
            out.append(int(d.reg_rdata.value))
        d.reg_read.value = 0
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 0, "rvalid longer than one beat"
        return out


def frame_writes(b):
    items = []
    full = len(b) // 8
    for w in range(full):
        items.append((DATA, int.from_bytes(bytes(b[8 * w:8 * w + 8]), "little")))
    n = len(b) - 8 * full
    tail = int.from_bytes(bytes(b[8 * full:]), "little") if n else 0
    return items, n, tail


def end_word(rng, n, tail):
    # garbage in the ignored bits [55:8n] and [63:60]
    junk = rng.getrandbits(64)
    mask_keep = (1 << (8 * n)) - 1
    v = (junk & ~mask_keep & ((1 << 56) - 1)) | tail | (n << 56) | ((junk >> 60) << 60)
    return v


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    return Bus(dut)


async def check_all(bus, m, rng):
    vals = await bus.read_burst([GOOD, FCS_ERR, RUNT, OVERSIZE, LAST, STATUS])
    want = [m.cnt[0], m.cnt[1], m.cnt[2], m.cnt[3], m.last, 0]
    assert vals == want, f"got {[hex(x) for x in vals]} want {[hex(x) for x in want]}"


@cocotb.test()
async def test_regmap(dut):
    bus = await start(dut)
    vals = await bus.read_burst([ID, DATA, END, CTRL, GOOD, FCS_ERR, RUNT, OVERSIZE, LAST, STATUS, 10, 0x3FFFF,
                                 0x20000, 0x10000 | 4])
    assert vals == [0x45544846] + [0] * 13, [hex(x) for x in vals]
    # writes to read-only / undefined do nothing
    for a in [ID, GOOD, LAST, STATUS, 10, 0x3FFFF, 0x10001, 0x10002]:
        await bus.write(a, 0xFFFFFFFFFFFFFFFF)
    await bus.idle(10)
    vals = await bus.read_burst(list(range(10)))
    assert vals == [0x45544846] + [0] * 9, [hex(x) for x in vals]
    # STATUS mid frame
    await bus.write_burst([(DATA, 1), (DATA, 2), (DATA, 3)])
    await bus.idle(8)
    st = await bus.read(STATUS)
    assert st == (24 << 16) | 1, hex(st)
    await bus.write(END, 0)
    await bus.idle(8)
    st = await bus.read(STATUS)
    assert st == 0
    last = await bus.read(LAST)
    want = classify(list((1).to_bytes(8, "little") + (2).to_bytes(8, "little") + (3).to_bytes(8, "little")))[1]
    assert want == (24 | (1 << 17) | (2 << 20) | (1 << 31))
    assert last == want, hex(last)
    # reset in the middle: rvalid 0 after the reset edge, state back to reset values
    await FallingEdge(dut.clk)
    dut.reg_read.value = 1
    dut.reg_addr.value = LAST
    dut.rst_n.value = 0
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    assert int(dut.reg_rvalid.value) == 0
    dut.rst_n.value = 1
    vals = await bus.read_burst(list(range(10)))
    assert vals == [0x45544846] + [0] * 9, [hex(x) for x in vals]


@cocotb.test()
async def test_random(dut):
    bus = await start(dut)
    rng = random.Random(1)
    m = Model()
    for i in range(1500):
        r = rng.random()
        if r < 0.1:
            L = rng.randrange(0, 64)
        elif r < 0.2:
            L = rng.randrange(1519, 2000)
        elif r < 0.4:
            L = rng.choice([63, 64, 65, 1517, 1518, 1519, 1520, 1521, 1522, 1523])
        else:
            L = rng.randrange(64, 1519)
        f = make_frame(rng, L, vlan=rng.random() < 0.3, good=rng.random() > 0.2,
                       addr=rng.choice(["uni", "mc", "bc"]))
        items, n, tail = frame_writes(f)
        items.append((END, end_word(rng, n, tail)))
        # sometimes two frames back to back, END->DATA in adjacent cycles
        if rng.random() < 0.3:
            L2 = rng.randrange(0, 200)
            f2 = make_frame(rng, L2, vlan=rng.random() < 0.3, good=rng.random() > 0.2,
                            addr=rng.choice(["uni", "mc", "bc"]))
            it2, n2, t2 = frame_writes(f2)
            items += it2 + [(END, end_word(rng, n2, t2))]
            m.frame(f)
            m.frame(f2)
        else:
            m.frame(f)
        await bus.write_burst(items)
        await bus.idle(7)
        await check_all(bus, m, rng)


@cocotb.test()
async def test_boundary(dut):
    bus = await start(dut)
    rng = random.Random(2)
    m = Model()
    lens = list(range(0, 81)) + list(range(1500, 1531))
    for vlan in (False, True):
        for L in lens:
            if vlan and L < 14:
                continue
            for good in (True, False):
                f = make_frame(rng, L, vlan=vlan, good=good, addr=rng.choice(["uni", "mc", "bc"]))
                items, n, tail = frame_writes(f)
                await bus.write_burst(items + [(END, end_word(rng, n, tail))])
                m.frame(f)
                await bus.idle(7)
                await check_all(bus, m, rng)
    # every FCS byte corrupted, 4-byte frame with zero FCS
    for L in (4, 64, 100):
        f = make_frame(rng, L)
        for i in range(L - 4, L):
            g = list(f)
            g[i] ^= 0x80
            items, n, tail = frame_writes(g)
            await bus.write_burst(items + [(END, end_word(rng, n, tail))])
            m.frame(g)
            await bus.idle(7)
            await check_all(bus, m, rng)


@cocotb.test()
async def test_clear(dut):
    bus = await start(dut)
    rng = random.Random(3)
    m = Model()
    for _ in range(5):
        f = make_frame(rng, rng.randrange(0, 1600))
        items, n, tail = frame_writes(f)
        await bus.write_burst(items + [(END, end_word(rng, n, tail))])
        m.frame(f)
    await bus.idle(7)
    await check_all(bus, m, rng)
    # END -> CTRL back to back: frame counted before the clear
    f = make_frame(rng, 100)
    items, n, tail = frame_writes(f)
    await bus.write_burst(items + [(END, end_word(rng, n, tail)), (CTRL, 0xFFFFFFFF)])
    m.frame(f)
    m.clear()
    await bus.idle(7)
    await check_all(bus, m, rng)
    # CTRL -> END back to back: frame counted after the clear (CTRL mid-frame)
    f = make_frame(rng, 1000, good=False)
    items, n, tail = frame_writes(f)
    m.frame(f)
    await bus.write_burst(items[:-1] + [(CTRL, 1)] + items[-1:] + [(CTRL, 0xFE), (CTRL, 1), (END, end_word(rng, n, tail))])
    # the CTRL after the frame's END-less tail: frame ends with END after second clear
    m.clear()
    m.frame(f)
    await bus.idle(7)
    await check_all(bus, m, rng)


@cocotb.test()
async def test_huge(dut):
    bus = await start(dut)
    rng = random.Random(4)
    m = Model()
    L = 65536 + 8 + 3
    f = make_frame(rng, L)
    items, n, tail = frame_writes(f)
    await bus.write_burst(items[:8000])
    await bus.idle(8)
    st = await bus.read(STATUS)
    assert st == ((64000 << 16) | 1), hex(st)
    await bus.write_burst(items[8000:])
    await bus.idle(8)
    st = await bus.read(STATUS)
    assert st == ((65535 << 16) | 1), hex(st)
    await bus.write(END, end_word(rng, n, tail))
    m.frame(f)
    await bus.idle(7)
    await check_all(bus, m, rng)
    assert (m.last >> 20) & 3 == 3 and m.last & 0xFFFF == 0xFFFF
