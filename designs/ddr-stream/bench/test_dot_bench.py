# The Builder's bench of ddr_dot_role (proves nothing; the Verifier's tests/ do).
# Shell model: register bus on shell_clk, a host DMA responder, two Avalon-MM DIMM models on comp_clk (latency, ready,
# return rate configurable). Checks: results (block in DDR, mailbox), burst rule (spec §6), beat counts, JOB_CYCLES
# bounds (spec §5), beats per cycle on large jobs.
import random

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

TOP = "ddr_dot_role"
METRICS = {}

BEAT = 128
PAGE = 4096
MAXN = 8388608


def dimm_of(x):
    return (x >> 12) & 1, ((x >> 13) << 12) | (x & 0xFFF)


def flat_of(d, daddr):
    return ((daddr >> 12) << 13) | (d << 12) | (daddr & 0xFFF)


class Mem:
    """Flat DDR, sparse by beat (flat beat number -> 1024-bit int)."""

    def __init__(self):
        self.beats = {}

    def write_bytes(self, x, data):
        x0 = x - (x % BEAT)
        buf = bytearray(self.read_bytes(x0, ((x + len(data) + BEAT - 1) // BEAT) * BEAT - x0))
        buf[x - x0:x - x0 + len(data)] = data
        for i in range(0, len(buf), BEAT):
            self.beats[(x0 + i) // BEAT] = int.from_bytes(buf[i:i + BEAT], "little")

    def read_bytes(self, x, n):
        out = bytearray()
        b0, b1 = x // BEAT, (x + n - 1) // BEAT
        for b in range(b0, b1 + 1):
            out += self.beats.get(b, 0).to_bytes(BEAT, "little")
        off = x - b0 * BEAT
        return bytes(out[off:off + n])


class Dimm:
    def __init__(self, dut, d, mem, cfg, rng):
        self.dut, self.d, self.mem, self.rng = dut, d, mem, rng
        self.p = "amm_a_" if d == 0 else "amm_b_"
        self.set_cfg(cfg)
        self.cmds = []          # (daddr, burstcount) of each accepted read
        self.writes = []
        self.q = []             # [ready_cycle, daddr, remaining, next_beat]
        self.errors = []
        self.cycle = 0
        self.inflight = 0
        self.credit = 0.0
        self.accepted_cycles = []

    def set_cfg(self, cfg):
        self.cfg = dict(p_ready=1.0, lat=(100, 200), rate=1.0, gap=0)
        self.cfg.update(cfg)

    def sig(self, n):
        return getattr(self.dut, self.p + n)

    async def run(self):
        dut = self.dut
        self.sig("ready").value = 0
        self.sig("readdatavalid").value = 0
        self.sig("readdata").value = 0
        ready = 0
        while True:
            await RisingEdge(dut.comp_clk)
            self.cycle += 1
            if len(self.errors) > 20:
                self.sig("ready").value = 0
                self.sig("readdatavalid").value = 0
                continue
            rd, wr = int(self.sig("read").value), int(self.sig("write").value)
            # handshakes at this edge (ready was set a cycle ago)
            if ready and (rd or wr):
                if rd and wr:
                    self.errors.append("read and write together")
                addr = int(self.sig("address").value)
                bc = int(self.sig("burstcount").value)
                if rd:
                    if bc < 1 or bc > 32 or addr % BEAT or (addr % PAGE) // BEAT + bc > 32 or addr >= (1 << 31):
                        self.errors.append(f"bad read {addr:#x} bc {bc}")
                    else:
                        self.cmds.append((addr, bc))
                        self.accepted_cycles.append(self.cycle)
                        lo, hi = self.cfg["lat"]
                        self.q.append([self.cycle + self.rng.randint(lo, hi), addr, bc])
                        self.inflight += bc
                elif wr:
                    be = int(self.sig("byteenable").value)
                    wd = int(self.sig("writedata").value)
                    if bc != 1 or addr % BEAT:
                        self.errors.append(f"bad write {addr:#x} bc {bc}")
                    else:
                        x = flat_of(self.d, addr)
                        old = self.mem.beats.get(x // BEAT, 0)
                        mask = 0
                        for i in range(128):
                            if (be >> i) & 1:
                                mask |= 0xFF << (8 * i)
                        self.mem.beats[x // BEAT] = (old & ~mask) | (wd & mask)
                        self.writes.append((addr, be, self.cycle))
            ready = int(self.rng.random() < self.cfg["p_ready"])
            self.sig("ready").value = ready
            # return one beat at the configured rate
            # token bucket: rate beats per cycle on average, no banking beyond one beat while idle
            self.credit += self.cfg["rate"]
            v = 0
            if not (self.q and self.q[0][0] <= self.cycle and self.credit >= 1.0):
                self.credit = min(self.credit, 1.0)
            else:
                c = self.q[0]
                x = flat_of(self.d, c[1])
                b = x // BEAT
                if b not in self.mem.beats:
                    self.errors.append(f"read of unwritten beat {x:#x}")
                self.sig("readdata").value = self.mem.beats.get(b, 0)
                v = 1
                self.credit -= 1.0
                self.inflight -= 1
                c[1] += BEAT
                c[2] -= 1
                if c[2] == 0:
                    self.q.pop(0)
            self.sig("readdatavalid").value = v


class Host:
    """Host memory and the shell's DMA stream (host -> board reads only)."""

    def __init__(self, dut):
        self.dut = dut
        self.mem = {}
        self.cmds = []
        self.errors = []

    def put(self, addr, data):
        for i, byte in enumerate(data):
            self.mem[addr + i] = byte

    async def run(self):
        dut = self.dut
        for n in ("dma_cmd_ready", "dma_cpl_valid", "dma_cpl_error", "dma_abort", "dma_rx_valid", "dma_rx_last",
                  "dma_tx_ready"):
            getattr(dut, n).value = 0
        dut.dma_rx_data.value = 0
        dut.dma_rx_keep.value = 0
        pending = []
        frame = []
        cpl = False
        while True:
            await RisingEdge(dut.shell_clk)
            if int(dut.dma_cmd_ready.value) and int(dut.dma_cmd_valid.value):
                a, n = int(dut.dma_cmd_addr.value), int(dut.dma_cmd_bytes.value)
                self.cmds.append((a, n))
                if len(self.cmds) > 100000:
                    self.errors.append("too many dma commands")
                else:
                    pending.append((a, n))
            if int(dut.dma_rx_valid.value) and int(dut.dma_rx_ready.value):
                frame.pop(0)
                if not frame:
                    cpl = True
            elif cpl and int(dut.dma_cpl_valid.value) and int(dut.dma_cpl_ready.value):
                cpl = False
            dut.dma_cmd_ready.value = int(not pending and not frame and not cpl)
            if not frame and not cpl and pending:
                a, n = pending.pop(0)
                for i in range(0, n, 16):
                    w = bytes(self.mem.get(a + i + j, 0) for j in range(16))
                    frame.append((int.from_bytes(w, "little"), i + 16 == n))
            if frame:
                dut.dma_rx_valid.value = 1
                dut.dma_rx_data.value = frame[0][0]
                dut.dma_rx_keep.value = 0xFFFF
                dut.dma_rx_last.value = int(frame[0][1])
            else:
                dut.dma_rx_valid.value = 0
                dut.dma_rx_last.value = 0
            dut.dma_cpl_valid.value = int(cpl and not frame)


class Bench:
    def __init__(self, dut, seed, cfg_a=None, cfg_b=None):
        self.dut = dut
        self.rng = random.Random(seed)
        self.np = np.random.default_rng(seed)
        self.mem = Mem()
        self.dimms = [Dimm(dut, 0, self.mem, cfg_a or {}, self.rng), Dimm(dut, 1, self.mem, cfg_b or {}, self.rng)]
        self.host = Host(dut)
        self.shell_cycle = 0
        self.comp_cycle = 0

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.shell_clk, 10, unit="ns").start())
        dut.reg_read.value = 0
        dut.reg_write.value = 0
        dut.reg_addr.value = 0
        dut.reg_wdata.value = 0
        dut.shell_reset.value = 1
        dut.comp_reset.value = 1
        await Timer(1500, unit="ps")
        cocotb.start_soon(Clock(dut.comp_clk, 5, unit="ns").start())
        for dm in self.dimms:
            cocotb.start_soon(dm.run())
        cocotb.start_soon(self.host.run())
        cocotb.start_soon(self._count())
        for _ in range(10):
            await RisingEdge(dut.shell_clk)
        dut.shell_reset.value = 0
        for _ in range(6):
            await RisingEdge(dut.comp_clk)
        dut.comp_reset.value = 0
        for _ in range(200):
            if (await self.rd(3)) & 0x10:
                return
        raise AssertionError("ddr_online never rose")

    async def _count(self):
        while True:
            await RisingEdge(self.dut.comp_clk)
            self.comp_cycle += 1

    async def wr(self, idx, val):
        dut = self.dut
        dut.reg_write.value = 1
        dut.reg_addr.value = idx
        dut.reg_wdata.value = val & ((1 << 64) - 1)
        await RisingEdge(dut.shell_clk)
        dut.reg_write.value = 0

    async def rd(self, idx):
        dut = self.dut
        dut.reg_read.value = 1
        dut.reg_addr.value = idx
        await RisingEdge(dut.shell_clk)
        dut.reg_read.value = 0
        await RisingEdge(dut.shell_clk)
        assert int(dut.reg_rvalid.value) == 1, "no rvalid"
        return int(dut.reg_rdata.value)

    def check_models(self):
        for dm in self.dimms:
            assert not dm.errors, f"DIMM {dm.d}: {dm.errors[:5]}"
        assert not self.host.errors, self.host.errors[:5]

    def place(self, x, vals):
        """Vector at flat x with garbage around it in its first and last beats."""
        x0 = x - x % BEAT
        n = len(vals) * 2
        x1 = ((x + n + BEAT - 1) // BEAT) * BEAT
        g = bytearray(self.np.integers(1, 256, x1 - x0, dtype=np.uint8).tobytes())
        g[x - x0:x - x0 + n] = vals.astype("<i2").tobytes()
        self.mem.write_bytes(x0, bytes(g))

    async def job(self, a, b, n, r, va, vb, poll_limit=200_000, check=True):
        for dm in self.dimms:
            dm.cmds.clear()
            dm.writes.clear()
            dm.accepted_cycles.clear()
        # poison the result block (the rest of its beat may hold a vector's bytes)
        rbeat = r - r % BEAT
        self.mem.write_bytes(r, bytes(self.rng.randrange(256) for _ in range(24)))
        before = self.mem.read_bytes(rbeat, BEAT)
        await self.wr(32, a)
        await self.wr(33, b)
        await self.wr(34, n)
        await self.wr(35, r)
        await self.wr(2, 2)
        c0 = self.comp_cycle
        await self.wr(2, 1)
        for i in range(poll_limit):
            st = await self.rd(3)
            if st & 2:
                break
            if i % 256 == 0:
                self.check_models()
        else:
            raise AssertionError("job never done")
        c1 = self.comp_cycle
        assert st & 1 == 0 and st & 8 == 0, f"STATUS {st:#x}"
        await self.wr(4, 0)
        mb = [await self.rd(5) for _ in range(3)]
        cyc = await self.rd(7)
        ba = await self.rd(12)
        bb = await self.rd(13)
        diag = [await self.rd(i) for i in range(40, 48)]
        self.check_models()
        res = {"cyc": cyc, "ba": ba, "bb": bb, "M": c1 - c0, "diag": diag}
        if not check:
            return res
        # reference
        dot = int(np.dot(va.astype(np.int64), vb.astype(np.int64)))
        sa = int(va.astype(np.int64).sum())
        exp = [dot & (2**64 - 1), sa & (2**64 - 1), n]
        assert mb == exp, f"mailbox {[hex(v) for v in mb]} != {[hex(v) for v in exp]}"
        blk = self.mem.read_bytes(r, 24)
        got = [int.from_bytes(blk[i:i + 8], "little") for i in (0, 8, 16)]
        assert got == exp, f"block {[hex(v) for v in got]} != {[hex(v) for v in exp]}"
        after = self.mem.read_bytes(rbeat, BEAT)
        o = r - rbeat
        assert after[:o] == before[:o] and after[o + 24:] == before[o + 24:], "bytes beside the block changed"
        # burst rule and beat counts
        want = {0: [], 1: []}
        for x in (a, b):
            bf, bl = x // BEAT, (x + 2 * n - 1) // BEAT
            p = bf // 32
            while p * 32 <= bl:
                s, e = max(bf, p * 32), min(bl, p * 32 + 31)
                d, da = dimm_of(s * BEAT)
                want[d].append((da, e - s + 1))
                p += 1
        for d in (0, 1):
            assert sorted(self.dimms[d].cmds) == sorted(want[d]), f"DIMM {d} commands differ"
        assert ba == sum(c for _, c in want[0]) and bb == sum(c for _, c in want[1]), f"beats {ba} {bb}"
        wr_all = self.dimms[0].writes + self.dimms[1].writes
        assert len(wr_all) == 1, f"{len(wr_all)} writes"
        # JOB_CYCLES: lower bound (first read accept .. write accept), upper bound M
        firsts = [dm.accepted_cycles[0] for dm in self.dimms if dm.accepted_cycles]
        lower = wr_all[0][2] - min(firsts)
        assert lower <= cyc <= res["M"], f"JOB_CYCLES {cyc} not in [{lower}, {res['M']}]"
        res["lower"] = lower
        for v in diag:
            assert v <= cyc
        return res

    def vec(self, n, kind="rand"):
        if kind == "rand":
            v = self.np.integers(-32768, 32768, n, dtype=np.int32).astype(np.int16)
            if n > 4:
                v[0], v[-1], v[n // 2] = -32768, 32767, -32768
            return v
        if kind == "min":
            return np.full(n, -32768, dtype=np.int16)
        return np.full(n, 32767, dtype=np.int16)


@cocotb.test()
async def test_small(dut):
    bn = Bench(dut, 1, {"lat": (5, 40), "p_ready": 0.7}, {"lat": (5, 40), "p_ready": 0.8})
    await bn.start()
    cases = [1, 2, 3, 31, 32, 33, 63, 64, 65, 127, 128, 129, 2047, 2048, 2049, 4095, 4097, 5000, 12345]
    bases = [0x0000, 0x0040, 0x1000, 0x1040, 0x0F80, 0x0FC0, 0x2FC0, 0x7000]
    jobs = 0
    for n in cases:
        for k in range(3):
            a = 0x100000 + bn.rng.choice(bases) + 0x40000 * k
            b = 0x900000 + bn.rng.choice(bases) + 0x40000 * k
            r = 0x2000000 + bn.rng.choice([0, 0x40, 0x1000, 0x1040])
            va, vb = bn.vec(n), bn.vec(n)
            bn.place(a, va)
            bn.place(b, vb)
            await bn.job(a, b, n, r, va, vb)
            jobs += 1
    # A == B, all -32768 (dot beyond 32 bits), max N edge of 4 GiB
    n = 3000
    va = bn.vec(n, "min")
    bn.place(0x300040, va)
    await bn.job(0x300040, 0x300040, n, 0x2000040, va, va)
    n = 70
    va, vb = bn.vec(n), bn.vec(n, "max")
    a = (1 << 32) - 256               # near the top of the flat space (70 elements end below 2^32)
    bn.place(a, va)
    bn.place(0x500000, vb)
    await bn.job(a, 0x500000, n, (1 << 32) - 64, va, vb)
    dut._log.info(f"small: {jobs + 2} jobs passed")


@cocotb.test()
async def test_reject(dut):
    bn = Bench(dut, 2)
    await bn.start()

    async def try_start(a, b, n, r, want):
        await bn.wr(32, a)
        await bn.wr(33, b)
        await bn.wr(34, n)
        await bn.wr(35, r)
        await bn.wr(2, 3)
        st = await bn.rd(3)
        cause = await bn.rd(36)
        assert cause == want, f"cause {cause:#x} != {want:#x} for {a:#x} {b:#x} {n} {r:#x}"
        assert st & 8 and not st & 1, f"STATUS {st:#x}"
    await try_start(0, 0x1000, 0, 0, 0x1)
    await try_start(0, 0x1000, MAXN + 1, 0, 0x2)
    await try_start(1, 0x1001, 5, 0x20, 0x1C)
    await try_start(0xFFFFFFC0, 0, 33, 0, 0x20)
    await try_start(0x100000040, 0, 1, 0, 0x20)
    await try_start(0, 0x100000040, 0, 0, 0x41)
    await try_start(0, 0, 1, 1 << 32, 0x80)
    await try_start(0, 0, (1 << 64) - 1, (1 << 64) - 64, 0x82)
    for d in bn.dimms:
        assert not d.cmds and not d.writes, "a refused start reached DDR"
    # accepted at the edge: 0xFFFFFFC0, N = 32
    va, vb = bn.vec(32), bn.vec(32)
    bn.place(0xFFFFFFC0, va)
    bn.place(0x10000, vb)
    await bn.job(0xFFFFFFC0, 0x10000, 32, 0xFFFFFF80, va, vb)
    assert await bn.rd(36) == 0
    # busy: a second start during a job
    n = 20000
    va, vb = bn.vec(n), bn.vec(n)
    bn.place(0x200000, va)
    bn.place(0x400040, vb)
    await bn.wr(32, 0x200000)
    await bn.wr(33, 0x400040)
    await bn.wr(34, n)
    await bn.wr(35, 0x800000)
    await bn.wr(2, 3)
    await bn.wr(2, 1)
    assert await bn.rd(36) == 0x100
    for _ in range(100000):
        st = await bn.rd(3)
        if st & 2:
            break
    assert st & 0xA == 0xA, f"STATUS {st:#x}"
    await bn.wr(4, 0)
    dot = int(np.dot(va.astype(np.int64), vb.astype(np.int64))) & (2**64 - 1)
    assert await bn.rd(5) == dot
    assert await bn.rd(37) == 2
    assert await bn.rd(38) == 9
    bn.check_models()


@cocotb.test()
async def test_dma_then_job(dut):
    bn = Bench(dut, 3, {"lat": (20, 60)}, {"lat": (20, 60)})
    await bn.start()
    n = 3000
    va, vb = bn.vec(n), bn.vec(n)
    ha, hb = 0x10000, 0x40000
    bn.host.put(ha, va.astype("<i2").tobytes())
    bn.host.put(hb, vb.astype("<i2").tobytes())
    da, db = 0x6040, 0x9000
    # neighbours of the vectors in DDR are unwritten beats: write garbage there first via the model
    bn.mem.write_bytes(da - 0x40, bytes(range(64)))
    bn.mem.write_bytes(db + 6000, bytes(range(80)))
    for (h, d) in ((ha, da), (hb, db)):
        nbytes = ((2 * n + 63) // 64) * 64
        await bn.wr(19, 4)
        await bn.wr(16, h)
        await bn.wr(17, d)
        await bn.wr(18, nbytes)
        await bn.wr(19, 1)
        st = await bn.rd(3)
        assert st & 4, "dma_busy not set"
        await bn.wr(2, 1)              # a start while the loader runs: refused, bit 9
        c = await bn.rd(36)
        assert c & 0x200, f"cause {c:#x}"
        for _ in range(100000):
            s = await bn.rd(20)
            if s & 2:
                break
        assert s & 0xFC0000 == 0, f"DMA_STATUS {s:#x}"
        assert await bn.rd(21) == nbytes
    await bn.job(da, db, n, 0x20000, va, vb)


async def big(dut, seed, n, cfg_a, cfg_b, a, b, name):
    bn = Bench(dut, seed, cfg_a, cfg_b)
    await bn.start()
    va, vb = bn.vec(n), bn.vec(n)
    bn.place(a, va)
    bn.place(b, vb)
    res = await bn.job(a, b, n, 0x7FFF0000 + 0x40, va, vb, poll_limit=1_000_000)
    bpc = (res["ba"] + res["bb"]) / res["cyc"]
    METRICS[name + "_beats_per_cycle"] = round(bpc, 4)
    METRICS[name + "_job_cycles"] = res["cyc"]
    METRICS[name + "_M_minus_cycles"] = res["M"] - res["cyc"]
    dut._log.info(f"{name}: N={n} JOB_CYCLES={res['cyc']} beats={res['ba']}+{res['bb']} "
                  f"bpc={bpc:.4f} lower={res['lower']} M={res['M']} diag={res['diag']}")


@cocotb.test()
async def test_wrap_slow_fast(dut):
    # DIMM A fast (1 beat/cycle, latency 20..40), DIMM B slow (1 beat every 10 cycles): credits fill, FIFOs wrap
    await big(dut, 4, 131072 + 77, {"lat": (20, 40), "rate": 1.0}, {"lat": (100, 200), "rate": 0.1},
              0x1000040, 0x3000000, "slow_fast")


@cocotb.test()
async def test_bandwidth(dut):
    # 0.667 beats/cycle per DIMM, latency 100..200, ready 0.9; A and B from DIMM A's page starts
    await big(dut, 5, 1048576, {"lat": (100, 200), "rate": 0.667, "p_ready": 0.9},
              {"lat": (100, 200), "rate": 0.667, "p_ready": 0.9}, 0x10000000, 0x20000000, "bw_1mi")


@cocotb.test()
async def test_bandwidth_8mi(dut):
    # the board's large case: N = 8,388,608, A and B from DIMM A's page starts, same DIMM model as test_bandwidth
    await big(dut, 6, MAXN, {"lat": (100, 200), "rate": 0.667, "p_ready": 0.9},
              {"lat": (100, 200), "rate": 0.667, "p_ready": 0.9}, 0x10000000, 0x20000000, "bw_8mi")
