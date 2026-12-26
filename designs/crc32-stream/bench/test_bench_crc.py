# Builder 自己的 bench（不证明任何需求）：逐拍参考模型 + zlib.crc32 对比。
import random
import zlib

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "crc32_stream"

START, DATA, LB, CRC, COUNT = 0, 1, 2, 3, 4
M64 = (1 << 64) - 1


class Model:
    """按 spec §4 的逐拍模型：沿 t 接受读 -> 返回沿 t 之前状态，在沿 t+2 被采到。"""

    def __init__(self):
        self.reset()
        self.pending = []  # [(edge_due, value)]

    def reset(self):
        self.buf = b""
        self.p = 8

    def state_read(self, addr):
        if addr == CRC:
            return zlib.crc32(self.buf)
        if addr == COUNT:
            return len(self.buf) & M64
        return 0

    def apply_write(self, addr, v):
        if addr == START:
            self.buf = b""
            self.p = 8
        elif addr == DATA:
            self.buf += v.to_bytes(8, "little")[: self.p]
            self.p = 8
        elif addr == LB:
            if 1 <= v <= 8:
                self.p = v


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = Model()
        self.edge = 0
        self.errors = 0
        self.reads = 0
        self.prev_w = None  # write accepted at previous edge (applied before the read of this edge)

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        for _ in range(3):
            await RisingEdge(d.clk)
        d.rst_n.value = 1
        self.m = Model()

    async def cycle(self, rd=None, wr=None, rst=False):
        """驱动一拍：rd=addr 或 None，wr=(addr, v) 或 None。"""
        d = self.dut
        d.rst_n.value = 0 if rst else 1
        d.reg_read.value = 1 if rd is not None else 0
        d.reg_write.value = 1 if wr is not None else 0
        addr = rd if rd is not None else (wr[0] if wr is not None else random.randrange(1 << 18))
        if rd is not None and wr is not None:
            addr = rd
            wr = (rd, wr[1])
        d.reg_addr.value = addr
        d.reg_wdata.value = wr[1] if wr is not None else random.getrandbits(64)
        await RisingEdge(d.clk)
        self.edge += 1
        e = self.edge
        # 采样本沿的 rvalid/rdata（沿前驱动值）
        await ReadOnly()
        # 模型：写在沿 t 接受，读在沿 t 看到 <= t-1 的写
        if rst:
            self.m.reset()
            self.m.pending = [x for x in self.m.pending if x[0] <= e]
            self.prev_w = None
        else:
            if self.prev_w is not None:
                self.m.apply_write(*self.prev_w)
            self.prev_w = None
            if rd is not None:
                self.m.pending.append((e + 2, self.m.state_read(addr)))
                self.reads += 1
            if wr is not None:
                self.prev_w = wr
        await Timer(1, unit="ns")


async def run_cycle(b, rd=None, wr=None, rst=False):
    """驱动后，在下一个沿采样检查 rvalid（沿 t+2 采到的是 t 的读）。"""
    d = b.dut
    # 本沿将要采到的 rvalid 值：现在（沿前）的 reg_rvalid
    rv = int(d.reg_rvalid.value)
    rdv = int(d.reg_rdata.value)
    due = [x for x in b.m.pending if x[0] == b.edge + 1]
    # 注意：reg_rvalid 在沿 e 被采到 = 沿 e 之前的值
    if due:
        if not rv:
            b.errors += 1
            d._log.error(f"edge {b.edge+1}: expected rvalid")
        elif rdv != due[0][1]:
            b.errors += 1
            d._log.error(f"edge {b.edge+1}: rdata {rdv:#x} != {due[0][1]:#x}")
        b.m.pending.remove(due[0])
    elif rv:
        b.errors += 1
        d._log.error(f"edge {b.edge+1}: stray rvalid")
    await b.cycle(rd, wr, rst)
    if rst:
        b.m.pending = [x for x in b.m.pending if x[0] <= b.edge]


async def flush(b, n=4):
    for _ in range(n):
        await run_cycle(b)


@cocotb.test()
async def test_frames_zlib(dut):
    b = Bench(dut)
    await b.start()
    rng = random.Random(1)
    lens = [1, 7, 8, 9, 4095, 4096] + [rng.randint(1, 600) for _ in range(150)]
    for L in lens:
        data = bytes(rng.getrandbits(8) for _ in range(L))
        await run_cycle(b, wr=(START, rng.getrandbits(64)))
        nw = (L + 7) // 8
        for i in range(nw):
            chunk = data[8 * i: 8 * i + 8]
            if len(chunk) < 8:
                await run_cycle(b, wr=(LB, len(chunk)))
                chunk = chunk + bytes(rng.randint(1, 255) for _ in range(8 - len(chunk)))
            await run_cycle(b, wr=(DATA, int.from_bytes(chunk, "little")))
        await run_cycle(b, rd=CRC)
        await run_cycle(b, rd=COUNT)
        assert zlib.crc32(b.m.buf) == zlib.crc32(data)
    await flush(b)
    assert b.errors == 0, f"{b.errors} errors"


@cocotb.test()
async def test_random_mix(dut):
    """逐拍随机读写、同拍读写、连续读、非法 LAST_BYTES、随机复位。"""
    b = Bench(dut)
    await b.start()
    rng = random.Random(2)
    lbvals = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 15, 16, M64, (1 << 32) | 3, (1 << 63) | 5]
    for _ in range(30000):
        r = rng.random()
        rd = wr = None
        rst = False
        if r < 0.003:
            rst = True
        else:
            if rng.random() < 0.6:
                a = rng.choices([START, DATA, LB, CRC, COUNT, 5, 0x3FFFF, rng.randrange(1 << 18)],
                                [1, 30, 6, 1, 1, 1, 1, 1])[0]
                v = rng.choice(lbvals) if a == LB else rng.getrandbits(64)
                wr = (a, v)
            if rng.random() < 0.4:
                rd = rng.choice([CRC, COUNT, CRC, COUNT, START, DATA, LB, 7, 0x3FFFF])
                if wr is not None:
                    # 同拍读写：同一地址
                    wr = (rd, wr[1] if wr[0] != LB else wr[1])
        await run_cycle(b, rd=rd, wr=wr, rst=rst)
    await flush(b)
    dut._log.info(f"reads checked: {b.reads}")
    assert b.errors == 0, f"{b.errors} errors"


@cocotb.test()
async def test_latency_and_reset(dut):
    """定向：读延迟恰好 2；读在途时复位不多出 rvalid；LAST_BYTES 例子 COUNT=11。"""
    b = Bench(dut)
    await b.start()
    d = dut
    await run_cycle(b, wr=(START, 0))
    await run_cycle(b, wr=(LB, 3))
    await run_cycle(b, wr=(DATA, 0x1122334455667788))
    await run_cycle(b, wr=(DATA, 0xFFFFFFFFFFFFFFFF))
    # 直接看延迟：读在沿 t 接受
    d.reg_read.value = 1
    d.reg_write.value = 0
    d.reg_addr.value = COUNT
    await RisingEdge(d.clk)  # 沿 t
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 0
    await Timer(1, unit="ns")
    d.reg_read.value = 0
    await RisingEdge(d.clk)  # t+1
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 1, "rvalid 应在 t+1 之后拉高"
    assert int(d.reg_rdata.value) == 11
    await RisingEdge(d.clk)  # t+2 采到 1；之后拉低
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 0
    await Timer(1, unit="ns")
    # 读在 e-1 接受，沿 e 复位：e+1 起不得有 rvalid
    d.reg_read.value = 1
    d.reg_addr.value = CRC
    await RisingEdge(d.clk)  # e-1
    await Timer(1, unit="ns")
    d.reg_read.value = 0
    d.rst_n.value = 0
    await RisingEdge(d.clk)  # e
    await Timer(1, unit="ns")
    d.rst_n.value = 1
    for _ in range(4):
        await RisingEdge(d.clk)
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0, "复位后多出 rvalid"
    await Timer(1, unit="ns")
    # 复位后 COUNT=0、CRC=0
    b2 = Bench(dut)
    b2.edge = 0
    await run_cycle(b2, rd=COUNT)
    await run_cycle(b2, rd=CRC)
    await flush(b2)
    assert b2.errors == 0
