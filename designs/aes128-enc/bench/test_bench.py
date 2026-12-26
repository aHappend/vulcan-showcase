"""Builder's bench for aes128_enc (proves nothing; the Verifier's tests/ do).

Edge discipline (spec R-1..R-7): every step happens at a falling edge F_e just before rising edge e: the outputs read
there are the values sampled at edge e, and the inputs set there are sampled at edge e.
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from ref_aes import key_expansion, encrypt_block

TOP = "aes128_enc"

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    def ref(key: bytes, pt: bytes) -> bytes:
        e = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        out = e.update(pt) + e.finalize()
        assert out == encrypt_block(key_expansion(key), pt)
        return out
except ImportError:  # pragma: no cover
    def ref(key: bytes, pt: bytes) -> bytes:
        return encrypt_block(key_expansion(key), pt)

ID, STATUS, KEY0, KEY1, PT0, PT1, CT0, CT1, BLOCKS, DROPPED = range(10)
M64 = (1 << 64) - 1


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.edge = 0
        self.answers = []   # (edge sampled, rdata) of every rvalid seen

    async def step(self, rd=0, wr=0, addr=0, wdata=0, rst_n=1):
        """Drive the inputs sampled at the next edge; return (edge, rvalid, rdata) sampled at that edge."""
        d = self.dut
        await FallingEdge(d.clk)
        self.edge += 1
        rv = int(d.reg_rvalid.value)
        rdat = int(d.reg_rdata.value)
        d.rst_n.value = rst_n
        d.reg_read.value = rd
        d.reg_write.value = wr
        d.reg_addr.value = addr
        d.reg_wdata.value = wdata
        # rvalid = rvalid_q & rst_n: what edge e samples depends on the rst_n just driven
        await cocotb.triggers.Timer(1, "ns")
        rv = int(d.reg_rvalid.value)
        if rv:
            self.answers.append((self.edge, rdat))
        return self.edge, rv, rdat

    async def write(self, addr, data):
        await self.step(wr=1, addr=addr, wdata=data)

    async def read(self, addr):
        await self.step(rd=1, addr=addr)
        _, rv, rdat = await self.step()
        assert rv == 1, f"no rvalid one edge after read of {addr}"
        return rdat

    async def reset(self, n=3):
        for _ in range(n):
            await self.step(rst_n=0)


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    for s in ("reg_read", "reg_write", "reg_addr", "reg_wdata"):
        getattr(dut, s).value = 0
    dut.rst_n.value = 0
    b = Bus(dut)
    await b.reset()
    return b


def split(x: bytes):
    return int.from_bytes(x[:8], "big"), int.from_bytes(x[8:], "big")


async def encrypt(b: Bus, key: bytes | None, pt: bytes):
    if key is not None:
        k0, k1 = split(key)
        await b.write(KEY0, k0)
        await b.write(KEY1, k1)
    p0, p1 = split(pt)
    await b.write(PT0, p0)
    await b.write(PT1, p1)
    for _ in range(20):
        st = await b.read(STATUS)
        if st & 1:
            break
    else:
        raise AssertionError("DONE never set")
    c0 = await b.read(CT0)
    c1 = await b.read(CT1)
    return c0.to_bytes(8, "big") + c1.to_bytes(8, "big")


@cocotb.test()
async def test_kat(dut):
    b = await setup(dut)
    assert await b.read(ID) == 0x4145533132380001
    # FIPS-197 C.1
    ct = await encrypt(b, bytes(range(16)), bytes.fromhex("00112233445566778899aabbccddeeff"))
    assert ct.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a", ct.hex()
    # FIPS-197 Appendix B
    ct = await encrypt(b, bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c"),
                       bytes.fromhex("3243f6a8885a308d313198a2e0370734"))
    assert ct.hex() == "3925841d02dc09fbdc118597196a0b32", ct.hex()
    assert await b.read(KEY0) == 0 and await b.read(KEY1) == 0
    assert await b.read(BLOCKS) == 2


@cocotb.test()
async def test_latency_and_rules(dut):
    """R-1 (L = 11), R-3, R-6 (CT holds, PT1 dropped), R-5, R-8, R-2 back-to-back reads, R-7 swallow."""
    b = await setup(dut)
    key = bytes(range(16))
    pt = bytes.fromhex("00112233445566778899aabbccddeeff")
    first = await encrypt(b, key, pt)
    p0, p1 = split(pt)
    for trial in range(3):
        await b.write(PT0, p0)
        t, _, _ = await b.step(wr=1, addr=PT1, wdata=p1)  # the PT1 write sampled at edge t
        # a STATUS read issued at every edge t+1 .. t+12
        seen = {}
        for k in range(1, 14):
            e, rv, rd = await b.step(rd=1 if k <= 12 else 0, addr=STATUS)
            if rv:
                seen[e - 1] = rd   # answered at e, issued at e - 1
        lat = min(e - t for e, v in seen.items() if v & 1)
        assert lat == 11, f"L = {lat}"
        for e in range(t + 1, t + 11):
            assert seen[e] == 0x2, (e - t, hex(seen[e]))
        assert seen[t + 11] == 0x1
    # R-6: CT holds the previous block while busy; PT1 while busy dropped; KEY write while busy does not disturb
    k2 = bytes(random.Random(1).getrandbits(8) for _ in range(16))
    p2 = bytes(random.Random(2).getrandbits(8) for _ in range(16))
    a0, a1 = split(k2)
    await b.write(KEY0, a0)
    await b.write(KEY1, a1)
    q0, q1 = split(p2)
    await b.write(PT0, q0)
    d0 = await b.read(DROPPED)
    await b.write(PT1, q1)
    await b.write(PT1, 0x1234)            # dropped
    await b.write(KEY0, 0xdeadbeef)       # does not affect the block in flight
    c0 = await b.read(CT0)
    assert c0 == int.from_bytes(first[:8], "big")
    for _ in range(8):
        await b.step()
    assert (await b.read(STATUS)) == 1
    ct = (await b.read(CT0)).to_bytes(8, "big") + (await b.read(CT1)).to_bytes(8, "big")
    assert ct == ref(k2, p2)
    assert (await b.read(DROPPED)) == d0 + 1
    assert (await b.read(PT1)) == 0x1234
    # R-8: undefined and aliased addresses
    assert (await b.read(0x20002)) == 0
    assert (await b.read(10)) == 0
    await b.write(0x20005, 0x55)          # aliased PT1: ignored, no start
    assert (await b.read(PT1)) == 0x1234
    assert (await b.read(STATUS)) == 1
    # R-2 back-to-back reads
    await b.step(rd=1, addr=ID)
    _, rv1, r1 = await b.step(rd=1, addr=PT1)
    _, rv2, r2 = await b.step()
    assert rv1 and rv2 and r1 == 0x4145533132380001 and r2 == 0x1234
    _, rv3, _ = await b.step()
    assert rv3 == 0
    # R-7: read issued at edge e-1, rst_n sampled 0 at edge e -> no answer at e; read at reset edge not answered
    await b.step(rd=1, addr=ID)
    _, rv, _ = await b.step(rst_n=0, rd=1, addr=ID)
    assert rv == 0
    _, rv, _ = await b.step()
    assert rv == 0
    # all cleared by reset
    for a in (STATUS, PT0, PT1, CT0, CT1, BLOCKS, DROPPED):
        assert (await b.read(a)) == 0, a
    # zero key after reset
    ct = await encrypt(b, None, bytes(16))
    assert ct == ref(bytes(16), bytes(16))


@cocotb.test()
async def test_random(dut):
    b = await setup(dut)
    rng = random.Random(12345)
    n = 0
    for i in range(300):
        key = bytes(rng.getrandbits(8) for _ in range(16))
        for j in range(3):
            pt = bytes(rng.getrandbits(8) for _ in range(16))
            ct = await encrypt(b, key if j == 0 else None, pt)
            assert ct == ref(key, pt), (i, j)
            n += 1
    assert (await b.read(BLOCKS)) == n
