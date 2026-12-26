# Builder 的自测（bench/）：经寄存器总线驱动 base64，参照 Python base64。不证明任何要求。
import base64
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "base64"

A_ID, A_CTRL, A_STAT, A_INLEN, A_OUTLEN, A_ERRPOS, A_OPCNT = 0, 1, 2, 3, 4, 5, 6
IN_BASE, OUT_BASE = 0x400, 0x600
M64 = (1 << 64) - 1

ALPHA = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")


def rule(text: bytes):
    """spec §7 的判错规则：返回 (class, pos)，0 表示无错。"""
    pad_done = False
    for i, c in enumerate(text):
        p = i % 4
        if c not in ALPHA and c != 0x3D:
            return 1, i
        if pad_done:
            return 2, i
        if c == 0x3D and p <= 1:
            return 2, i
        if p == 3 and text[i - 1] == 0x3D and c != 0x3D:
            return 2, i
        if p == 3 and (c == 0x3D or text[i - 1] == 0x3D):
            pad_done = True
    if len(text) % 4:
        return 3, len(text)
    return 0, 0


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.cyc = 0

    async def idle(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0

    async def write(self, a, v):
        d = self.dut
        d.reg_write.value = 1
        d.reg_read.value = 0
        d.reg_addr.value = a
        d.reg_wdata.value = v & M64
        await RisingEdge(d.clk)
        d.reg_write.value = 0

    async def read_at(self, a):
        """沿 n 采样读；返回沿 n+2 采样到的 (rvalid, rdata)。"""
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = a
        await RisingEdge(d.clk)          # n
        d.reg_read.value = 0
        await RisingEdge(d.clk)          # n+1：输出在此沿更新
        await ReadOnly()
        rv = int(d.reg_rvalid.value)
        rd = int(d.reg_rdata.value)
        await RisingEdge(d.clk)          # n+2
        await ReadOnly()
        rv2 = int(d.reg_rvalid.value)
        await RisingEdge(d.clk)
        assert rv == 1, f"addr {a:#x}: no rvalid"
        assert rv2 == 0, f"addr {a:#x}: rvalid longer than 1"
        return rd

    async def rd(self, a):
        return await self.read_at(a)


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    return Bus(dut)


def words(b: bytes):
    b = b + bytes((-len(b)) % 8)
    return [int.from_bytes(b[i:i + 8], "little") for i in range(0, len(b), 8)]


async def run_op(bus, mode, data: bytes, inlen=None, garbage=True):
    ws = words(data)
    if garbage and len(data) % 8:
        # 长度之外的字节放非法字符
        tail = len(data) % 8
        w = ws[-1]
        for k in range(tail, 8):
            w |= 0x21 << (8 * k)
        ws[-1] = w
    for i, w in enumerate(ws):
        await bus.write(IN_BASE + i, w)
    await bus.write(A_INLEN, len(data) if inlen is None else inlen)
    await bus.write(A_CTRL, mode)
    st = await bus.rd(A_STAT)   # 写后紧跟的读：沿 s+1 采样
    assert (st & 3) == 1, f"right after start STATUS={st:#x}"
    for _ in range(20000):
        st = await bus.rd(A_STAT)
        if (st & 3) == 2:
            break
    else:
        raise AssertionError("timeout")
    ol = await bus.rd(A_OUTLEN)
    ep = await bus.rd(A_ERRPOS)
    nw = (ol + 7) // 8 + 1
    out = b""
    for i in range(min(nw, 512)):
        w = await bus.rd(OUT_BASE + i)
        out += w.to_bytes(8, "little")
    tailb = out[ol:]
    assert tailb == bytes(len(tailb)), "bytes past OUT_LEN not 0"
    return st, ol, ep, out[:ol]


@cocotb.test()
async def test_basic(dut):
    bus = await setup(dut)
    assert await bus.rd(A_ID) == 0x42363401
    assert await bus.rd(A_STAT) == 0
    assert await bus.rd(0x3FFFF) == 0
    # 背靠背读：每拍一个读，2 拍后依次应答
    addrs = [A_ID, A_STAT, A_ID, 0x7, A_ID]
    got = []
    async def mon():
        while len(got) < len(addrs):
            await RisingEdge(dut.clk)
            await ReadOnly()
            if int(dut.reg_rvalid.value):
                got.append(int(dut.reg_rdata.value))
    m = cocotb.start_soon(mon())
    for a in addrs:
        dut.reg_read.value = 1
        dut.reg_addr.value = a
        await RisingEdge(dut.clk)
    dut.reg_read.value = 0
    await m
    await RisingEdge(dut.clk)
    assert got == [0x42363401, 0, 0x42363401, 0, 0x42363401], got

    # RFC 4648 向量
    for raw in [b"", b"f", b"fo", b"foo", b"foob", b"fooba", b"foobar"]:
        st, ol, ep, out = await run_op(bus, 1, raw)
        exp = base64.b64encode(raw)
        assert (st, ol, out) == (0x102, len(exp), exp), (raw, hex(st), ol, out)
        st, ol, ep, out = await run_op(bus, 2, exp)
        assert (st, ol, out) == (0x202, len(raw), raw), (exp, hex(st), ol, out)

    # §7 表
    table = [b"QQ==", b"QR==", b"QUI=", b"QQ=A", b"Q!", b"QQ=", b"QQ=!", b"QQ==!", b"QQ==A",
             b"A=AA", b"QQQ==", b"QUJD=", b"=", b"QUI==", b"QQ==QQ==", b"QUJD\n", b"QUJDR",
             b"QUJDRUZH"]
    for t in table:
        await check_dec(bus, t)

    # 超限、非法 CONTROL
    for mode, n in [(1, 3073), (2, 4097), (1, 1 << 63), (2, M64), (1, 0x10000)]:
        st, ol, ep, out = await run_op(bus, mode, b"", inlen=n)
        assert st == (mode << 8) | (4 << 4) | 0x6 and ol == 0 and ep == 0, hex(st)
    cnt0 = await bus.rd(A_OPCNT)
    await bus.write(A_CTRL, 3)
    await bus.write(A_CTRL, 0x101)
    assert await bus.rd(A_OPCNT) == cnt0
    assert ((await bus.rd(A_STAT)) & 3) == 2


async def check_dec(bus, t):
    try:
        exp = base64.b64decode(t, validate=True)
        ok = True
    except Exception:
        ok = False
    cls, pos = rule(t)
    assert ok == (cls == 0), t
    st, ol, ep, out = await run_op(bus, 2, t)
    if ok:
        assert (st, ol, out) == (0x202, len(exp), exp), (t, hex(st), ol, out)
    else:
        assert (st, ol, ep) == (0x206 | (cls << 4), 0, pos), (t, hex(st), ol, ep, cls, pos)


@cocotb.test()
async def test_random(dut):
    bus = await setup(dut)
    rng = random.Random(1)
    lens = [0, 1, 2, 3, 4, 7, 8, 9, 3071, 3072] + [rng.randrange(0, 3073) for _ in range(6)]
    for n in lens:
        raw = bytes(rng.randrange(256) for _ in range(n))
        st, ol, ep, out = await run_op(bus, 1, raw)
        exp = base64.b64encode(raw)
        assert (st, ol, out) == (0x102, len(exp), exp), (n, hex(st), ol)
        st, ol, ep, out = await run_op(bus, 2, exp)
        assert (st, ol, out) == (0x202, n, raw), (n, hex(st), ol)
    # 随机错误
    for _ in range(60):
        n = rng.randrange(1, 40)
        txt = bytearray(base64.b64encode(bytes(rng.randrange(256) for _ in range(n))))
        k = rng.randrange(3)
        if k == 0:
            txt[rng.randrange(len(txt))] = rng.choice(b"!\n -\x00\x80")
        elif k == 1:
            txt[rng.randrange(len(txt))] = 0x3D
        else:
            del txt[rng.randrange(len(txt)):]
        await check_dec(bus, bytes(txt))


@cocotb.test()
async def test_busy_ignore(dut):
    bus = await setup(dut)
    raw = bytes(range(256)) * 12
    for i, w in enumerate(words(raw)):
        await bus.write(IN_BASE + i, w)
    await bus.write(A_INLEN, 3072)
    await bus.write(A_CTRL, 1)
    # 忙时写全部忽略
    await bus.write(IN_BASE, 0)
    await bus.write(A_INLEN, 5)
    await bus.write(A_CTRL, 2)
    assert await bus.rd(A_OPCNT) == 1
    assert await bus.rd(A_INLEN) == 3072
    assert await bus.rd(OUT_BASE) == 0
    for _ in range(20000):
        st = await bus.rd(A_STAT)
        if (st & 3) == 2:
            break
    ol = await bus.rd(A_OUTLEN)
    exp = base64.b64encode(raw)
    assert ol == len(exp)
    out = b""
    for i in range(512):
        out += (await bus.rd(OUT_BASE + i)).to_bytes(8, "little")
    assert out == exp
