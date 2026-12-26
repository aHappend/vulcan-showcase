# Builder's bench (proves nothing): irq_ctrl against a cycle-exact model of spec/architecture.md A-1..A-18, random
# traffic at random spacing (BUS_DATA accesses inside the occupancy are dropped), every reply compared bit for bit.
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

TOP = "irq_ctrl"

ID_VALUE = 0x4952_5143_0000_0001
M64 = (1 << 64) - 1
M32 = (1 << 32) - 1
CLINT, PLIC = 0x0200_0000, 0x0C00_0000


class Model:
    def __init__(self):
        self.bus_addr, self.bus_size, self.lines, self.count, self.occ = 0, 4, 0, 0, 0
        self.mtime, self.cmp, self.msip, self.mtip = 0, M64, 0, 0
        self.prio = [0] * 17
        self.en = self.thr = self.pend = self.insvc = self.lvl = self.elig = self.meip = 0
        self.events = {}     # cycle -> list of callables(t)
        self.replies = {}    # cycle -> value
        self.nxt = {}        # writes of this cycle's transition
        self.stats = dict(claims=0, completes=0, drops=0, mtip_edges=0, meip_edges=0, msip_edges=0)

    def at(self, c, fn):
        self.events.setdefault(c, []).append(fn)

    def status(self):
        return (self.meip << 11) | (self.mtip << 7) | (self.msip << 3)

    def softreg(self, idx):
        return {0: ID_VALUE, 1: self.bus_addr, 2: self.bus_size, 4: self.lines,
                5: self.status(), 6: self.count}.get(idx, 0)

    # ---------------------------------------------------------------- CLINT (executes at cycle t)
    def clint_r32(self, o):
        return {0x0: self.msip, 0x4000: self.cmp & M32, 0x4004: self.cmp >> 32,
                0xBFF8: self.mtime & M32, 0xBFFC: self.mtime >> 32}.get(o, 0)

    def clint_exec(self, t, o, size, write, wd, T):
        if not write:
            v = self.clint_r32(o) if size == 4 else (self.clint_r32(o + 4) << 32) | self.clint_r32(o)
            self.replies[T + 8] = v
            return
        parts = [(o, wd & M32)] if size == 4 else [(o, wd & M32), (o + 4, wd >> 32)]
        mt, cm, ms = self.mtime, self.cmp, self.msip
        mt_w = False
        for oo, w in parts:
            if oo == 0x0:
                ms = w & 1
            elif oo == 0x4000:
                cm = (cm & ~M32 & M64) | w
            elif oo == 0x4004:
                cm = (cm & M32) | (w << 32)
            elif oo == 0xBFF8:
                mt = (mt & ~M32 & M64) | w
                mt_w = True
            elif oo == 0xBFFC:
                mt = (mt & M32) | (w << 32)
                mt_w = True
        self.nxt["cmp"], self.nxt["msip"] = cm, ms
        if mt_w:
            self.nxt["mtime"] = mt

    # ---------------------------------------------------------------- PLIC (evaluates S(t), effect at end of t+5)
    def plic_eval(self, t, o, write, wd, T):
        eff = {}
        if not write:
            if 4 <= o <= 0x40 and o % 4 == 0:
                v = self.prio[o // 4]
            elif o == 0x1000:
                v = self.pend
            elif o == 0x2000:
                v = self.en
            elif o == 0x200000:
                v = self.thr
            elif o == 0x200004:
                best, bp = 0, 0
                for i in range(1, 17):
                    if (self.pend >> i) & (self.en >> i) & 1 and self.prio[i] > bp:
                        best, bp = i, self.prio[i]
                v = best
                if best:
                    eff["claim"] = best
            else:
                v = 0
            self.replies[T + 8] = v
        else:
            w = wd & M32
            if 4 <= o <= 0x40 and o % 4 == 0:
                eff["prio"] = (o // 4, w & 7)
            elif o == 0x2000:
                eff["en"] = w & 0x1FFFE
            elif o == 0x200000:
                eff["thr"] = w & 7
            elif o == 0x200004:
                if 1 <= w <= 16 and (self.en >> w) & 1:
                    eff["complete"] = w
        if eff:
            self.at(t + 5, lambda tt, e=eff: self.nxt.update({"plic": e}))

    # ---------------------------------------------------------------- one cycle: state(t) + strobe(t) -> state(t+1)
    def step(self, t, op):
        self.nxt = {}
        nb = {}
        if op is not None:
            kind, idx, val = op
            if idx == 3:
                if self.occ == 0:
                    nb["count"] = (self.count + 1) & M64
                    nb["occ"] = 7
                    a, s = self.bus_addr, self.bus_size
                    legal = s in (4, 8) and a % s == 0 and (
                        (a >> 16) == 0x0200 or ((a >> 26) == 0x03 and s == 4))
                    wd = val if s == 8 else (val & M32)
                    if kind == "r":
                        self.replies[t + 8] = 0
                    if legal and (a >> 16) == 0x0200:
                        self.at(t + 2, lambda tt, o=a & 0xFFFF, s=s, w=(kind == "w"), wd=wd, T=t:
                                self.clint_exec(tt, o, s, w, wd, T))
                    elif legal:
                        self.at(t + 1, lambda tt, o=a & 0x3FFFFFF, w=(kind == "w"), wd=wd, T=t:
                                self.plic_eval(tt, o, w, wd, T))
                else:
                    self.stats["drops"] += 1
                    if kind == "r":
                        self.replies[t + 8] = 0
            elif kind == "r":
                self.replies[t + 8] = self.softreg(idx)
            else:
                if idx == 1:
                    nb["bus_addr"] = val & M32
                elif idx == 2:
                    nb["bus_size"] = val & 0xF
                elif idx == 4:
                    nb["lines"] = val & 0x1FFFE
        for fn in self.events.pop(t, []):
            fn(t)
        # transition
        gt = 0
        for i in range(1, 17):
            if self.prio[i] > self.thr:
                gt |= 1 << i
        elig_n = self.pend & self.en & gt
        meip_n = int(self.elig != 0)
        mtip_n = int(self.mtime >= self.cmp)
        mtime_n = self.nxt.get("mtime", (self.mtime + 1) & M64)
        e = self.nxt.get("plic", {})
        claimed = (1 << e["claim"]) if "claim" in e else 0
        completed = (1 << e["complete"]) if "complete" in e else 0
        self.stats["claims"] += int(claimed != 0)
        self.stats["completes"] += int(completed & self.insvc != 0)
        self.stats["mtip_edges"] += int(mtip_n != self.mtip)
        self.stats["meip_edges"] += int(meip_n != self.meip)
        self.stats["msip_edges"] += int(self.nxt.get("msip", self.msip) != self.msip)
        pend_n = (self.pend & ~claimed) | (self.lvl & ~self.pend & ~self.insvc)
        insvc_n = (self.insvc | claimed) & ~completed
        if "prio" in e:
            self.prio[e["prio"][0]] = e["prio"][1]
        if "en" in e:
            self.en = e["en"]
        if "thr" in e:
            self.thr = e["thr"]
        self.lvl = self.lines
        self.pend, self.insvc = pend_n, insvc_n
        self.elig, self.meip, self.mtip, self.mtime = elig_n, meip_n, mtip_n, mtime_n
        self.cmp = self.nxt.get("cmp", self.cmp)
        self.msip = self.nxt.get("msip", self.msip)
        self.occ = nb.get("occ", max(self.occ - 1, 0))
        for k in ("count", "bus_addr", "bus_size", "lines"):
            if k in nb:
                setattr(self, k, nb[k])


ADDRS = ([CLINT + o for o in (0x0, 0x4, 0x8, 0x4000, 0x4004, 0x4008, 0xBFF8, 0xBFFC, 0xBFF0, 0x2)]
         + [PLIC + 4 * i for i in range(0, 18)]
         + [PLIC + o for o in (0x1000, 0x1004, 0x2000, 0x2004, 0x2080, 0x200000, 0x200004, 0x200008,
                               0x201000, 0x201004, 0x3FFFFFC, 0x200002)]
         + [0x0201_0000, 0x1000_0000, 0x0BFF_FFFC, 0x0, 0xFFFF_FFFC])
CLAIM = PLIC + 0x200004


def pick_addr(rng):
    r = rng.random()
    if r < 0.30:
        return CLAIM
    if r < 0.40:
        return PLIC + 0x2000
    if r < 0.55:
        return PLIC + 4 * rng.randrange(1, 17)
    if r < 0.60:
        return PLIC + 0x200000
    if r < 0.75:
        return rng.choice([CLINT, CLINT + 0x4000, CLINT + 0x4004, CLINT + 0xBFF8, CLINT + 0xBFFC])
    return rng.choice(ADDRS)


@cocotb.test()
async def test_random_cycle_exact(dut):
    rng = random.Random(cocotb.RANDOM_SEED)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1          # rst_n high from this cycle: R
    m = Model()
    t = 0
    checked = 0
    n_cycles = 60000
    for _ in range(n_cycles):
        # outputs of cycle t
        rv = int(dut.reg_rvalid.value)
        want = t in m.replies
        assert rv == int(want), f"cycle {t}: rvalid {rv}, model {want}"
        if rv:
            got = int(dut.reg_rdata.value)
            assert got == m.replies[t], f"cycle {t}: rdata {got:#x}, model {m.replies[t]:#x}"
            del m.replies[t]
            checked += 1
        # inputs of cycle t
        op = None
        r = rng.random()
        if r < 0.40:
            op = None
        elif r < 0.52:
            op = ("r", 5, 0)
        elif r < 0.57:
            op = ("r", rng.choice([0, 1, 2, 4, 6, 7, 262143, 3 | (1 << 17)]), 0)
        elif r < 0.67:
            op = ("w", 1, pick_addr(rng) | (rng.getrandbits(32) << 32 if rng.random() < 0.1 else 0))
        elif r < 0.71:
            op = ("w", 2, rng.choice([4, 4, 4, 4, 4, 4, 8, 8, 0, 5, 12, 0x14]))
        elif r < 0.75:
            op = ("w", 4, rng.getrandbits(64) if rng.random() < 0.2 else rng.getrandbits(17))
        elif r < 0.90:
            op = ("r", 3, 0)
        else:
            a = m.bus_addr
            if a == CLAIM:
                v = rng.randrange(0, 19)
            elif (a & ~0xF) == CLINT + 0x4000 or (a & ~0x7) == CLINT + 0xBFF8:
                base = m.mtime
                v = (base + rng.randrange(-30, 80)) & M64 if rng.random() < 0.7 else rng.getrandbits(64)
                if a & 4:
                    v >>= 32
            elif a == PLIC + 0x2000:
                v = rng.getrandbits(32)
            else:
                v = rng.getrandbits(64) if rng.random() < 0.5 else rng.randrange(0, 9)
            op = ("w", 3, v)
        if rng.random() < 0.02:
            op = ("w", rng.choice([0, 5, 6, 9]), rng.getrandbits(64))
        if op is not None:
            kind, idx, val = op
            dut.reg_addr.value = idx
            dut.reg_wdata.value = val & M64
            dut.reg_read.value = int(kind == "r")
            dut.reg_write.value = int(kind == "w")
        else:
            dut.reg_read.value = 0
            dut.reg_write.value = 0
        m.step(t, op if op is None else (op[0], op[1], op[2] & M64))
        await FallingEdge(dut.clk)
        t += 1
    dut._log.info(f"{n_cycles} cycles, {checked} replies compared; stats {m.stats}")
    assert checked > n_cycles // 4
    s = m.stats
    assert s["claims"] > 50 and s["completes"] > 20 and s["drops"] > 1000
    assert s["mtip_edges"] > 20 and s["meip_edges"] > 50 and s["msip_edges"] > 10
