"""The Builder's bench for packbits (not evidence): spec fixed vectors, random data, bus rules, worst-case cycles."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

from pb_model import OK, OVER, TRUNC, decode, encode

TOP = "packbits"

ID, CTRL, IN_LEN, OUT_MAX, STATUS, OUT_LEN, OP_COUNT = 0, 1, 2, 3, 4, 5, 6
IN_BUF, OUT_BUF = 0x400, 0x800
M64 = (1 << 64) - 1


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.edge = 0
        self.pending = []      # edges at which reads were sampled

    async def cycle(self, read=None, write=None):
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        d.reg_write.value = 0
        if read is not None:
            d.reg_read.value = 1
            d.reg_addr.value = read
        if write is not None:
            d.reg_write.value = 1
            d.reg_addr.value = write[0]
            d.reg_wdata.value = write[1] & M64
        await RisingEdge(d.clk)
        self.edge += 1
        if read is not None:
            self.pending.append(self.edge)
        await ReadOnly()
        got = None
        if int(d.reg_rvalid.value):
            assert self.pending, f"rvalid without a read at edge {self.edge}"
            r = self.pending.pop(0)
            assert self.edge == r + 2, f"read at edge {r} answered at {self.edge}"
            got = int(d.reg_rdata.value)
        else:
            assert not (self.pending and self.pending[0] + 2 == self.edge), "read not answered at r+2"
        return got

    async def write(self, addr, data):
        await self.cycle(write=(addr, data))

    async def reads(self, addrs):
        res = []
        for a in addrs:
            g = await self.cycle(read=a)
            if g is not None:
                res.append(g)
        while self.pending:
            g = await self.cycle()
            if g is not None:
                res.append(g)
        assert len(res) == len(addrs)
        return res

    async def read(self, addr):
        return (await self.reads([addr]))[0]


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    return Bus(dut)


def words(data: bytes):
    pad = data + bytes((-len(data)) % 8)
    return [int.from_bytes(pad[i:i + 8], "little") for i in range(0, len(pad), 8)]


async def load(bus, data: bytes):
    for j, w in enumerate(words(data)):
        await bus.write(IN_BUF + j, w)


async def run_op(bus, cmd, in_len, out_max=None, limit=None):
    """Start, poll STATUS each cycle; returns (status, cycles d-s)."""
    if out_max is not None:
        await bus.write(OUT_MAX, out_max)
    await bus.write(IN_LEN, in_len)
    await bus.write(CTRL, cmd)
    s = bus.edge
    B = 0x100 if cmd == 2 else 0
    n = 0
    while True:
        got = await bus.cycle(read=STATUS)
        n += 1
        if got is not None:
            r = bus.edge - 2
            if got & 1:
                assert got == (0x001 | B), f"busy STATUS {got:#x}"
            else:
                d = r
                # drain
                while bus.pending:
                    await bus.cycle()
                return got, d - s
        assert limit is None or n < limit + 10, "no done within the limit"


async def read_out(bus, nbytes, extra=2):
    nw = min(516, (nbytes + 7) // 8 + extra)
    ws = await bus.reads([OUT_BUF + j for j in range(nw)])
    raw = b"".join(w.to_bytes(8, "little") for w in ws)
    assert all(x == 0 for x in raw[nbytes:]), "bytes past OUT_LEN not 0"
    return raw[:nbytes]


async def check_enc(bus, data: bytes, tag=""):
    want = encode(data)
    await load(bus, data)
    c0 = await bus.read(OP_COUNT)
    st, cyc = await run_op(bus, 1, len(data), limit=8 * len(data) + 64)
    assert st == 0x002, f"{tag} enc status {st:#x}"
    assert cyc >= 2 and cyc <= 8 * len(data) + 64, f"{tag} enc cycles {cyc}"
    ol, c1 = await bus.reads([OUT_LEN, OP_COUNT])
    assert c1 == c0 + 1
    assert ol == len(want), f"{tag} OUT_LEN {ol} want {len(want)}"
    got = await read_out(bus, ol)
    assert got == want, f"{tag} enc bytes differ: got {got[:40].hex()} want {want[:40].hex()}"
    return want, cyc


async def check_dec(bus, stream: bytes, m: int, tag="", load_it=True):
    res, want = decode(stream, m)
    if load_it:
        await load(bus, stream)
    st, cyc = await run_op(bus, 2, len(stream), out_max=m)
    exp = {OK: 0x102, TRUNC: 0x106, OVER: 0x10A}[res]
    assert st == exp, f"{tag} dec status {st:#x} want {exp:#x}"
    ol = await bus.read(OUT_LEN)
    assert ol == len(want), f"{tag} dec OUT_LEN {ol} want {len(want)}"
    assert cyc >= 2 and cyc <= 8 * (len(stream) + ol) + 64, f"{tag} dec cycles {cyc}"
    got = await read_out(bus, ol)
    assert got == want, f"{tag} dec bytes differ"
    return cyc


def H(s):
    return bytes.fromhex(s.replace(" ", ""))


ALT63 = bytes([0x10, 0x11] * 63)
ENC_FIXED = [
    ("E1", H("41 41"), H("01 41 41")),
    ("E2", H("41 41 42 42 42"), H("01 41 41 FE 42")),
    ("E3", H("41 42 42 42"), H("00 41 FE 42")),
    ("E4", b"A" * 130, H("81 41 01 41 41")),
    ("E5", b"A" * 129 + b"B", H("81 41 01 41 42")),
    ("E6", H("41 42 41 41 41 43"), H("01 41 42 FE 41 00 43")),
    ("E7", b"", b""),
    ("E8", b"A", H("00 41")),
    ("E9", ALT63 + b"\x10" + H("FF FF 01"), H("7F") + ALT63 + H("10 FF 01 FF 01")),
    ("E10", ALT63 + H("10 11 22 22 22"), H("7F") + ALT63 + H("10 11 FE 22")),
    ("E11", ALT63 + H("33 33 44"), H("7F") + ALT63 + H("33 33 00 44")),
    ("E12", b"A" * 131, H("81 41 FE 41")),
    ("E13", b"A" * 256, H("81 41 81 41")),
    ("E14", H("41 41 42 42 43 43"), H("05 41 41 42 42 43 43")),
    ("E15", ALT63 + H("10 11 55"), H("7F") + ALT63 + H("10 11 00 55")),
    ("E16", H("41 41 41"), H("FE 41")),
    ("E17", b"\x07" * 4096, H("81 07") * 32),
    ("E18", bytes([0, 1] * 2048), (H("7F") + bytes([0, 1] * 64)) * 32),
]

DEC_FIXED = [
    ("D1", H("02 41 42"), 4096, 0x106, H("")),
    ("D2", H("00 41 FF"), 4096, 0x106, H("41")),
    ("D3", H("FD 41"), 3, 0x10A, H("")),
    ("D4", H("FD 41"), 4, 0x102, H("41 41 41 41")),
    ("D5", H("02 41 42"), 2, 0x10A, H("")),
    ("D6", H(""), 0, 0x102, H("")),
    ("D7", H("80"), 0, 0x102, H("")),
    ("D8", H("00 41"), 0, 0x10A, H("")),
    ("D9", H("80 00 41 80"), 1, 0x102, H("41")),
    ("D10", H("FF"), 4096, 0x106, H("")),
    ("D11", H("7F"), 4096, 0x106, H("")),
    ("D12", H("81 41"), 128, 0x102, b"A" * 128),
    ("D13", H("81 41"), 127, 0x10A, H("")),
    ("D14", H("FE 41 FE"), 4, 0x10A, H("41 41 41")),
    ("D15", H("FE 41 FE"), 4096, 0x106, H("41 41 41")),
]


@cocotb.test()
async def test_regs_and_fixed(dut):
    bus = await setup(dut)
    r = await bus.reads([ID, CTRL, IN_LEN, OUT_MAX, STATUS, OUT_LEN, OP_COUNT, 7, 0x3FF, IN_BUF, OUT_BUF, 0x3FFFF])
    assert r == [0x5041434B42495453, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], [hex(x) for x in r]
    await bus.write(IN_LEN, 0xDEADBEEF12345678)
    await bus.write(OUT_MAX, M64)
    assert await bus.reads([IN_LEN, OUT_MAX]) == [0xDEADBEEF12345678, M64]
    # fixed vectors
    for tag, data, want in ENC_FIXED:
        assert encode(data) == want, f"model {tag}"
        got, cyc = await check_enc(bus, data, tag)
        dut._log.info(f"{tag}: L={len(data)} cycles={cyc}")
    for tag, stream, m, st, want in DEC_FIXED:
        assert decode(stream, m)[1] == want, f"model {tag}"
        await check_dec(bus, stream, m, tag)
    # rejections (LIMITS)
    for cmd, inl, om, exp in [(1, 4097, 0, 0x012), (1, 1 << 32, 0, 0x012), (2, 8193, 0, 0x112),
                              (2, 10, 4097, 0x112), (2, 10, 1 << 63, 0x112), (1, M64, 0, 0x012),
                              (2, 8192, 1 << 12 | 1 << 40, 0x112)]:
        c0 = await bus.read(OP_COUNT)
        await bus.write(OUT_MAX, om)
        await bus.write(IN_LEN, inl)
        await bus.write(CTRL, cmd)
        r = await bus.reads([STATUS, OUT_LEN, OP_COUNT, OUT_BUF, OUT_BUF + 1])
        assert r == [exp, 0, c0 + 1, 0, 0], (cmd, hex(inl), hex(om), [hex(x) for x in r])
    # 00 and 11 commands are ignored
    st0 = await bus.read(STATUS)
    c0 = await bus.read(OP_COUNT)
    for cmd in (0, 3, 0xFC, 0xFFFFFFFFFFFFFFFF):
        await bus.write(CTRL, cmd)
    assert await bus.reads([STATUS, OP_COUNT]) == [st0, c0]
    # boundaries accepted: enc 4096, dec 8192 / 4096
    await check_enc(bus, bytes(random.Random(1).randrange(256) for _ in range(4096)), "enc4096")
    s = (H("80") * 4096) + (H("FF 41") * 2048)
    await check_dec(bus, s, 4096, "dec8192")


@cocotb.test()
async def test_busy_rules(dut):
    bus = await setup(dut)
    data = bytes([0, 1] * 512)
    want = encode(data)
    await load(bus, data)
    await bus.write(IN_LEN, len(data))
    await bus.write(CTRL, 1)
    s = bus.edge
    # while busy: writes ignored, reads see the busy state
    await bus.write(IN_LEN, 5)
    await bus.write(OUT_MAX, 7)
    await bus.write(IN_BUF, 0x1111111111111111)
    await bus.write(CTRL, 2)
    r = await bus.reads([STATUS, OUT_LEN, OUT_BUF, IN_LEN, OUT_MAX, OP_COUNT])
    assert r == [0x001, 0, 0, len(data), 0, 0], [hex(x) for x in r]
    while (await bus.read(STATUS)) & 1:
        pass
    assert await bus.reads([STATUS, OUT_LEN, OP_COUNT]) == [0x002, len(want), 1]
    assert await read_out(bus, len(want)) == want
    # IN_BUF unchanged: encode again
    await check_enc(bus, data, "again")
    # CTRL write on the edge right after done, i.e. back to back with polling
    dut._log.info(f"started at {s}")


@cocotb.test()
async def test_random(dut):
    bus = await setup(dut)
    rng = random.Random(12345)

    def runs(L, lens):
        out = bytearray()
        prev = -1
        while len(out) < L:
            b = rng.randrange(256)
            if b == prev:
                continue
            out += bytes([b]) * rng.choice(lens)
            prev = b
        return bytes(out[:L])

    cases = []
    for L in [0, 1, 2, 3, 4, 126, 127, 128, 129, 130, 131, 255, 256, 257, 383, 384, 385, 4095, 4096]:
        cases.append(("same", bytes([rng.randrange(256)]) * L))
        cases.append(("diff", bytes(((i % 2) * 0x55 + i // 2) & 0xFF for i in range(L)) if L else b""))
    for _ in range(60):
        L = rng.choice([rng.randrange(0, 64), rng.randrange(0, 600), rng.randrange(0, 4097)])
        kind = rng.randrange(4)
        if kind == 0:
            d = runs(L, [1, 2, 3, 127, 128, 129, 130, 131, 256, rng.randrange(1, 300)])
        elif kind == 1:
            d = runs(L, [1, 1, 2, 2, 3, 4])
        elif kind == 2:
            d = bytes(rng.choice(b"AB") for _ in range(L))
        else:
            d = bytes(rng.randrange(256) for _ in range(L))
        cases.append((f"k{kind}", d))
    for i, (kind, d) in enumerate(cases):
        enc, cyc = await check_enc(bus, d, f"#{i} {kind} L={len(d)}")
        # roundtrip
        await check_dec(bus, enc, len(d), f"#{i} rt")
        if i % 4 == 0 and len(d) > 0:
            # tighter OUT_MAX on the same stream: over at a segment boundary
            await check_dec(bus, enc, rng.randrange(len(d)), f"#{i} over", load_it=False)
            # truncated stream
            cut = rng.randrange(len(enc))
            await check_dec(bus, enc[:cut], 4096, f"#{i} cut", load_it=True)


@cocotb.test()
async def test_dec_fuzz(dut):
    bus = await setup(dut)
    rng = random.Random(777)
    for i in range(300):
        n = rng.randrange(0, 40)
        s = bytearray()
        for _ in range(n):
            c = rng.choice([0x80, rng.randrange(0, 8), rng.randrange(0x78, 0x80), rng.randrange(0x81, 0x100),
                            0xFF, 0x81, 0x7F, 0x00])
            s.append(c)
            k = rng.choice([0, 1, 1, 1, 2, rng.randrange(0, 130)])
            s += bytes(rng.randrange(256) for _ in range(k))
        m = rng.choice([0, 1, 2, 3, 4, 127, 128, 129, rng.randrange(0, 4097), 4096])
        await check_dec(bus, bytes(s[:8192]), m, f"fuzz#{i}")


@cocotb.test()
async def test_worst_cycles(dut):
    bus = await setup(dut)
    rng = random.Random(5)
    d = bytes([0, 1] * 2048)
    _, cyc = await check_enc(bus, d, "enc all-literal 4096")
    dut._log.info(f"WORST enc 4096 all-literal: {cyc} cycles (limit {8*4096+64})")
    d = bytes(rng.randrange(256) for _ in range(4096))
    _, cyc = await check_enc(bus, d, "enc random 4096")
    dut._log.info(f"enc 4096 random: {cyc} cycles")
    d = (b"AAABBB" * 683)[:4096]
    _, cyc = await check_enc(bus, d, "enc runs of 3")
    dut._log.info(f"enc 4096 runs of 3: {cyc} cycles")
    d = (b"AABB" * 1024)
    _, cyc = await check_enc(bus, d, "enc runs of 2")
    dut._log.info(f"enc 4096 runs of 2: {cyc} cycles")
    cyc = await check_dec(bus, H("80") * 8192, 0, "dec 8192 x 80")
    dut._log.info(f"WORST dec 8192 x 0x80 -> 0: {cyc} cycles (limit {8*8192+64})")
    s = bytes(x for i in range(4096) for x in (0, rng.randrange(256)))
    cyc = await check_dec(bus, s, 4096, "dec 4096 x (00 xx)")
    dut._log.info(f"dec 8192 in (00 xx) -> 4096: {cyc} cycles (limit {8*(8192+4096)+64})")
    s = H("FF 41") * 2048 + H("80") * 4096
    cyc = await check_dec(bus, s, 4096, "dec FF41 + 80")
    dut._log.info(f"dec 8192 in (FF 41)x2048 + 80x4096 -> 4096: {cyc} cycles")
    s = (H("7F") + bytes(range(128))) * 32 + H("80") * (8192 - 129 * 32)
    cyc = await check_dec(bus, s, 4096, "dec 7F lits")
    dut._log.info(f"dec 8192 in (7F+128)x32 + 80s -> 4096: {cyc} cycles")
