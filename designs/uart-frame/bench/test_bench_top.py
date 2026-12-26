# Builder's bench for uart_frame (top): bus timing, register map, WAIT,
# loopback frames against a small parser model, overflow. Falling-edge loop:
# inputs set at the falling edge of period (e, e+1) are sampled at edge e+1.
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

TOP = "uart_frame"

ID, CTRL, DIV, STATUS, TXLVL, RXLVL, TXDATA, RXDATA, WAIT = range(9)
GOOD, BAD, FERR, OVF, TXDROP, CLEAR = 0x10, 0x11, 0x12, 0x13, 0x14, 0x18


def crc16(data):
    c = 0xFFFF
    for b in data:
        c ^= b << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
    return c


class Parser:
    def __init__(self):
        self.st = "HUNT"
        self.good = self.bad = self.ferr = 0

    def feed(self, b, ferr):
        if ferr:
            self.ferr += 1
            self.st = "HUNT"
            return
        if self.st == "HUNT":
            if b == 0x7E:
                self.st = "LEN"
        elif self.st == "LEN":
            if b == 0 or b > 64:
                self.bad += 1
                self.st = "HUNT"
            else:
                self.n, self.pay, self.st = b, [], "PAY"
        elif self.st == "PAY":
            self.pay.append(b)
            if len(self.pay) == self.n:
                self.st = "HI"
        elif self.st == "HI":
            self.hi, self.st = b, "LO"
        else:
            if ((self.hi << 8) | b) == crc16(self.pay):
                self.good += 1
            else:
                self.bad += 1
            self.st = "HUNT"


class Bus:
    def __init__(self, dut):
        self.dut = dut

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        for _ in range(3):
            await FallingEdge(d.clk)
        d.rst_n.value = 1
        await FallingEdge(d.clk)

    async def write(self, a, v):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = a
        d.reg_wdata.value = v
        await FallingEdge(d.clk)
        d.reg_write.value = 0

    async def read(self, a, expect_lat=3, maxw=1100):
        """reg_read high in period (t-1, t); returns (value, periods until rvalid seen)."""
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = a
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        n = 1
        while True:
            if int(d.reg_rvalid.value):
                break
            assert int(d.reg_rdata.value) == 0, "rdata nonzero while rvalid low"
            await FallingEdge(d.clk)
            n += 1
            assert n < maxw, "no response"
        v = int(d.reg_rdata.value)
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 0, "rvalid longer than one cycle"
        if expect_lat is not None:
            assert n == expect_lat, f"read of {a:#x}: rvalid after {n} periods, want {expect_lat}"
        return v, n

    async def rd(self, a):
        return (await self.read(a))[0]

    async def wait_idle(self):
        while True:
            v, n = await self.read(WAIT, expect_lat=None)
            assert 3 <= n <= 961, n
            if v & 1:
                assert n >= 3
                return
            assert n == 961, f"busy WAIT answered after {n}"


@cocotb.test()
async def reset_and_map(dut):
    b = Bus(dut)
    await b.start()
    assert await b.rd(ID) == 0x5546524D00000002
    assert await b.rd(STATUS) == 0x6D
    assert await b.rd(DIV) == 868
    assert await b.rd(CTRL) == 0
    assert await b.rd(RXDATA) == 0x80000000
    assert await b.rd(0x8123) == 0x80000000
    for a in (TXLVL, RXLVL, TXDATA, GOOD, BAD, FERR, OVF, TXDROP, CLEAR, 0x09, 0x0F, 0x15, 0x19, 0x7FFF, 0x10000, 0x3FFFF):
        assert await b.rd(a) == 0, hex(a)
    v, n = await b.read(WAIT, expect_lat=None)
    assert (v, n) == (1, 3)
    # DIV clamp and high bits
    await b.write(DIV, 5)
    assert await b.rd(DIV) == 16
    await b.write(DIV, 0xFFFF_0000_0001_2345)
    assert await b.rd(DIV) == 0x2345
    await b.write(DIV, 0xFFFF)
    assert await b.rd(DIV) == 0xFFFF
    await b.write(CTRL, 0xFFFFFFFF)
    assert await b.rd(CTRL) == 1
    assert await b.rd(STATUS) == 0xED
    await b.write(ID, 0)
    assert await b.rd(ID) == 0x5546524D00000002
    # back-to-back reads every cycle: each answered 2 edges later
    d = dut
    seq = [ID, DIV, CTRL, STATUS, ID]
    want = [0x5546524D00000002, 0xFFFF, 1, 0xED, 0x5546524D00000002]
    got = []
    for i in range(len(seq) + 3):
        if i < len(seq):
            d.reg_read.value = 1
            d.reg_addr.value = seq[i]
        else:
            d.reg_read.value = 0
        if i >= 3:
            assert int(d.reg_rvalid.value) == 1
            got.append(int(d.reg_rdata.value))
        await FallingEdge(d.clk)
    assert got == want, got


@cocotb.test()
async def tx_drop_and_start_edge(dut):
    """T-1 example at the top (bus writes one per two periods), TXDROP, STATUS TX_FULL."""
    b = Bus(dut)
    await b.start()
    await b.write(DIV, 868)
    for i in range(1030):
        await b.write(TXDATA, i & 0xFF)
    # 1 in flight + 1024 buffered: the first char takes 8680 edges, so all writes
    # (2060 periods) fit before the first dequeue after byte 0.
    assert await b.rd(TXLVL) == 1024
    assert await b.rd(TXDROP) == 5
    st = await b.rd(STATUS)
    assert st & 0x3 == 0x2 and not (st & 0x4), hex(st)
    await b.write(CLEAR, 1)
    assert await b.rd(TXDROP) == 0


@cocotb.test()
async def loopback_frames(dut):
    """Loopback: good, bad CRC, bad LEN, injected ferr; RX buffer contents and counters."""
    b = Bus(dut)
    await b.start()
    rng = random.Random(5)
    model = Parser()
    for D in (16, 100, 17):
        await b.write(DIV, D)
        await b.write(CTRL, 1)
        stream = []
        # "123456789" good frame
        p = list(b"123456789")
        c = crc16(p)
        stream += [(x, 0) for x in [0x7E, 9] + p + [c >> 8, c & 0xFF]]
        for _ in range(6):
            n = rng.choice([1, 2, 64, rng.randrange(1, 65)])
            p = [rng.randrange(256) for _ in range(n)]
            c = crc16(p)
            fr = [0x7E, n] + p + [c >> 8, c & 0xFF]
            kind = rng.randrange(5)
            if kind == 1:
                fr[-1] ^= 1
            elif kind == 2:
                fr[1] = rng.choice([0, 65, 200])
                fr = fr[:2]
            stream += [(x, 0) for x in fr]
            if kind == 3:
                stream[-3] = (stream[-3][0], 1)  # injected stop=0 inside the frame
            if kind == 4:
                stream += [(0x55, 0), (0x7E, 1)]  # junk + ferr 0x7E in HUNT
        assert len(stream) <= 1024
        for x, inj in stream:
            await b.write(TXDATA, x | (inj << 8))
        await b.wait_idle()
        for x, inj in stream:
            model.feed(x, inj)
        assert await b.rd(RXLVL) == len(stream)
        for i, (x, inj) in enumerate(stream):
            v = await b.rd(RXDATA if i % 2 else 0x8000 + i)
            assert v == x | (inj << 8), (i, hex(v), x, inj)
        assert await b.rd(RXDATA) == 0x80000000
        assert await b.rd(GOOD) == model.good
        assert await b.rd(BAD) == model.bad
        assert await b.rd(FERR) == model.ferr
        await b.write(CTRL, 0)
    assert model.good > 3 and model.bad > 1 and model.ferr > 1


@cocotb.test()
async def loopback_off_and_overflow(dut):
    b = Bus(dut)
    await b.start()
    await b.write(DIV, 16)
    for i in range(20):
        await b.write(TXDATA, i)
    await b.wait_idle()
    assert await b.rd(RXLVL) == 0
    await b.write(CTRL, 1)
    for i in range(1000):
        await b.write(TXDATA, i & 0xFF)
    await b.wait_idle()
    for i in range(34):
        await b.write(TXDATA, 0x80 + i)
    await b.wait_idle()
    assert await b.rd(RXLVL) == 1024
    assert await b.rd(OVF) == 10
    assert (await b.rd(STATUS)) & 0x10
    for i in range(1024):
        v = await b.rd(RXDATA)
        want = (i & 0xFF) if i < 1000 else 0x80 + i - 1000
        assert v == want, (i, v)
    assert await b.rd(RXDATA) == 0x80000000
