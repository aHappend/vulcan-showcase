# Builder 的自测（bench/，不证明任何要求）：按 spec/architecture.md 第 3 到 6 节逐拍计算的模型，
# 每拍一次随机总线访问（读或写），逐拍比对 reg_rvalid / reg_rdata。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

TOP = "quad_dec"

GRAY = [(0, 0), (1, 0), (1, 1), (0, 1)]  # (A, B)
M32 = (1 << 32) - 1
M64 = (1 << 64) - 1
ID = 0x5155_4144_0000_0001


def sx(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


class Model:
    def __init__(self):
        self.reset()

    def reset(self):
        self.n = 0
        self.src_sel = 0
        self.zclr = 0
        self.filt = 0
        self.manual = 0
        self.vel_win = 0
        self.steps = 0
        self.per = 0
        self.gcfg = 0
        self.phase = 0
        self.gl = [0] * 4
        self.il = [0] * 4
        # 发生器
        self.busy = 0
        self.done = 0
        self.s = None
        self.run = None
        self.gstep = 0
        self.tc = 0
        # 解码核
        self.s1 = [0, 0, 0]
        self.s2 = [0, 0, 0]
        self.f = [0, 0, 0]
        self.fc = [0, 0, 0]
        self.pos = 0
        self.dir = 1
        self.err = 0
        self.idx = 0
        self.wc = 0
        self.net = 0
        self.vlast = 0
        self.vcnt = 0
        self.vbuf = [0] * 16
        self.k = 0  # 沿号（复位后的沿）

    # 沿 k 之后的发生器输出（self.k 是最近一次更新的沿号）
    def gen_out(self):
        a, b = GRAY[self.phase]
        z = 0
        r = self.run
        if r is not None:
            k = self.k
            gla = any(st <= k <= en and ph == 0 for (st, en, ph) in r["gl"])
            glb = any(st <= k <= en and ph == 1 for (st, en, ph) in r["gl"])
            a ^= int(gla)
            b ^= int(glb)
            z = int(k <= r["ztill"])
        return [a, b, z]

    def src(self):
        if self.src_sel:
            return [self.manual & 1, (self.manual >> 1) & 1, (self.manual >> 2) & 1]
        return self.gen_out()

    def quiet(self):
        sr = self.src()
        return int(all(sr[i] == self.s1[i] == self.s2[i] == self.f[i] for i in range(3)))

    def read(self, a):
        if a == 0:
            return ID
        if a == 1:
            return self.src_sel | (self.zclr << 1) | (self.filt << 8)
        if a == 2:
            return self.manual
        if a == 3:
            return self.busy | (self.done << 1) | (self.quiet() << 2) | (self.f[0] << 4) | (self.f[1] << 5) | (self.f[2] << 6)
        if a == 4:
            return sx(self.pos, 32) & M64
        if a == 5:
            return self.dir
        if a == 6:
            return self.err
        if a == 7:
            return self.idx
        if a == 9:
            return self.vel_win
        if a == 10:
            return self.vcnt
        if a == 11:
            return self.vlast & M64
        if a == 17:
            return self.steps
        if a == 18:
            return self.per
        if a == 19:
            return self.gcfg
        if a == 20:
            return self.phase
        if a == 21:
            return self.gstep
        if 24 <= a <= 27:
            return self.gl[a - 24]
        if 28 <= a <= 31:
            return self.il[a - 28]
        if 32 <= a <= 47:
            return self.vbuf[a - 32] & M64
        return 0

    def start_run(self):
        P = max(self.per, 1)
        S = self.steps
        s = self.k + 1  # 本沿
        zn = (self.gcfg >> 8) & 0xFFFF
        zw = (self.gcfg >> 24) & 0xFF
        gl = []
        E = S * P
        if S == 0:
            E = 0
        for g in self.gl:
            G = g & M32
            O = (g >> 32) & 0xFFFF
            W = (g >> 48) & 0xFF
            ph = (g >> 56) & 1
            if W != 0 and G < S:
                a = G * P + O + 1
                gl.append((s + a, s + a + W - 1, ph))
                E = max(E, a + W)
        if zn and zw and S >= zn:
            m = (S // zn) * zn
            E = max(E, m * P + zw)
        ill = set()
        for v in self.il:
            if (v >> 32) & 1:
                ill.add(v & M32)
        self.run = dict(s=s, P=P, S=S, E=E, gl=gl, zn=zn, zw=zw, ill=ill, gdir=self.gcfg & 1, ztill=-1)

    def edge(self, rst, wr, rd, addr, data):
        """一个上升沿。返回本沿读的数据（None 表示没读）。"""
        if rst:
            self.reset()
            return None
        rdata = self.read(addr) if rd else None
        k = self.k + 1
        busy0 = self.busy
        filt0 = self.filt
        src = self.src()
        w = (lambda a: wr and addr == a)
        start = w(16) and (data & 1) and not busy0
        init = w(8)

        # ---- 解码核
        if init:
            s1n = list(src); s2n = list(src); fn = list(src); fcn = [0, 0, 0]
            cnt = bad = zev = False
            up = 0
        else:
            s1n = list(src)
            s2n = list(self.s1)
            fn = [0, 0, 0]
            fcn = [0, 0, 0]
            for i in range(3):
                if self.s2[i] != self.f[i] and self.fc[i] >= filt0:
                    fn[i] = self.s2[i]; fcn[i] = 0
                elif self.s2[i] != self.f[i]:
                    fn[i] = self.f[i]; fcn[i] = self.fc[i] + 1
                else:
                    fn[i] = self.f[i]; fcn[i] = 0
            ca = fn[0] != self.f[0]
            cb = fn[1] != self.f[1]
            cnt = ca != cb
            bad = ca and cb
            zev = self.f[2] == 0 and fn[2] == 1
            up = 0
            if cnt:
                i0 = GRAY.index((self.f[0], self.f[1]))
                i1 = GRAY.index((fn[0], fn[1]))
                up = int(i1 == (i0 + 1) % 4)
        if init:
            posn = data & M32; dirn = (data >> 32) & 1; errn = 0; idxn = 0
        else:
            posn, dirn, errn, idxn = self.pos, self.dir, self.err, self.idx
            if w(4):
                posn = data & M32
            elif zev and self.zclr:
                posn = 0
            elif cnt:
                posn = (self.pos + (1 if up else -1)) & M32
            if cnt:
                dirn = up
            if w(6):
                errn = 0
            elif bad:
                errn = (self.err + 1) & M32
            if w(7):
                idxn = 0
            elif zev:
                idxn = (self.idx + 1) & M32
        d = (1 if up else -1) if cnt else 0

        # ---- 测速
        Wv = self.vel_win
        wcn, netn, vlastn, vcntn, vbufn = self.wc, self.net, self.vlast, self.vcnt, list(self.vbuf)
        if start:
            wcn = netn = vlastn = vcntn = 0
            vbufn = [0] * 16
        elif w(9) and not busy0:
            wcn = netn = 0
        elif Wv == 0:
            wcn = netn = 0
        else:
            if self.wc == Wv - 1:
                v = self.net + d
                vlastn = v
                if busy0 and self.vcnt < 16:
                    vbufn[self.vcnt] = v
                    vcntn = self.vcnt + 1
                wcn = netn = 0
            else:
                wcn = self.wc + 1
                netn = self.net + d

        # ---- 发生器
        phasen = self.phase
        busyn, donen, gstepn, tcn = self.busy, self.done, self.gstep, self.tc
        if start:
            busyn = 1; donen = 0; gstepn = 0
            self.start_run()  # run 里的 s 是本沿 k
        elif busy0:
            r = self.run
            t = k - r["s"]
            P = r["P"]
            if t > 0 and t % P == 0 and 1 <= t // P <= r["S"]:
                j = t // P - 1
                if j in r["ill"]:
                    phasen = (self.phase + 2) % 4
                elif r["gdir"]:
                    phasen = (self.phase - 1) % 4
                else:
                    phasen = (self.phase + 1) % 4
                gstepn = j + 1
                if r["zn"] and r["zw"] and (j + 1) % r["zn"] == 0:
                    r["ztill"] = k + r["zw"] - 1
            E = r["E"]
            if t == E + 1:
                tcn = 0
            elif t > E + 1:
                if self.tc >= filt0 + 4:
                    donen = 1; busyn = 0
                else:
                    tcn = self.tc + 1
        if w(20) and not busy0:
            phasen = data & 3

        # ---- 寄存器写
        if w(1):
            self.src_sel = data & 1; self.zclr = (data >> 1) & 1; self.filt = (data >> 8) & 0xFF
        if w(2):
            self.manual = data & 7
        if not busy0:
            if w(9): self.vel_win = data & ((1 << 25) - 1)
            if w(17): self.steps = data & M32
            if w(18): self.per = data & 0xFFFF
            if w(19): self.gcfg = data & 0xFFFFFF01
            if 24 <= addr <= 27 and wr: self.gl[addr - 24] = data & ((1 << 57) - 1)
            if 28 <= addr <= 31 and wr: self.il[addr - 28] = data & ((1 << 33) - 1)

        self.s1, self.s2, self.f, self.fc = s1n, s2n, fn, fcn
        self.pos, self.dir, self.err, self.idx = posn, dirn, errn, idxn
        self.wc, self.net, self.vlast, self.vcnt, self.vbuf = wcn, netn, vlastn, vcntn, vbufn
        self.phase, self.busy, self.done, self.gstep, self.tc = phasen, busyn, donen, gstepn, tcn
        self.k = k
        return rdata


def u(sig):
    v = sig.value
    try:
        return v.to_unsigned()
    except AttributeError:
        return int(v)


class Bench:
    def __init__(self, dut, rng):
        self.dut = dut
        self.m = Model()
        self.rng = rng
        self.cycles = 0
        self.reads = 0

    async def cycle(self, rst=0, wr=0, rd=0, addr=0, data=0):
        dut = self.dut
        dut.rst_n.value = 0 if rst else 1
        dut.reg_write.value = wr
        dut.reg_read.value = rd
        dut.reg_addr.value = addr
        dut.reg_wdata.value = data
        await RisingEdge(dut.clk)
        exp = self.m.edge(rst, wr, rd, addr, data)
        await ReadOnly()
        rv = u(dut.reg_rvalid)
        rdv = u(dut.reg_rdata)
        if exp is None:
            assert rv == 0, f"cycle {self.cycles}: rvalid without read"
            assert rdv == 0, f"cycle {self.cycles}: rdata {rdv:#x} without read"
        else:
            self.reads += 1
            assert rv == 1, f"cycle {self.cycles}: no rvalid"
            assert rdv == exp, f"cycle {self.cycles}: read {addr} got {rdv:#x} want {exp:#x}"
        self.cycles += 1
        await FallingEdge(dut.clk)

    async def write(self, a, d):
        await self.cycle(wr=1, addr=a, data=d)

    async def idle_read(self):
        r = self.rng
        if r.random() < 0.05:
            a = r.choice([r.randrange(0, 1 << 18), r.randrange(0, 64)])
        else:
            a = r.choice([3, 3, 4, 5, 6, 7, 10, 11, 20, 21, 32 + r.randrange(16), 0, 1, 2, 9, 17, 18, 19,
                          24 + r.randrange(4), 28 + r.randrange(4), 8, 16])
        if r.random() < 0.15:
            await self.cycle()
        else:
            await self.cycle(rd=1, addr=a)


async def setup(dut, seed):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    b = Bench(dut, random.Random(seed))
    dut.reg_write.value = 0
    dut.reg_read.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    await FallingEdge(dut.clk)
    await b.cycle(rst=1)
    await b.cycle(rst=1)
    return b


def rand_cfg(r, small=True):
    filt = r.choice([0, 0, 1, 2, 3, 5]) if small else r.randrange(256)
    per = r.choice([0, 1, 2, 3, filt + 1, filt + 2, filt + 4, r.randrange(1, 30)])
    steps = r.choice([0, 1, 2, 3, r.randrange(4, 40)])
    zn = r.choice([0, 0, 1, 2, 3, r.randrange(1, 10)])
    zw = r.choice([0, 1, 2, r.randrange(1, 12)])
    gdir = r.randrange(2)
    gls = []
    for _ in range(4):
        if r.random() < 0.5:
            gls.append(r.randrange(0, max(steps, 1) + 2) | (r.randrange(0, 3 * max(per, 1) + 3) << 32) |
                       (r.choice([0, 1, 2, 3, filt, filt + 1, r.randrange(1, 10)]) << 48) | (r.randrange(2) << 56))
        else:
            gls.append(0)
    ils = []
    for _ in range(4):
        ils.append((r.randrange(0, max(steps, 1) + 2) | (r.randrange(2) << 32)) if r.random() < 0.4 else 0)
    vw = r.choice([0, 1, 2, 3, 7, r.randrange(1, 60)])
    return filt, per, steps, zn, zw, gdir, gls, ils, vw


@cocotb.test()
async def test_reset_and_regs(dut):
    b = await setup(dut, 1)
    # 复位值：所有地址读一遍
    for a in list(range(64)) + [0x3FFFF, 0x100, 0x20000]:
        await b.cycle(rd=1, addr=a)
    # 每个可写寄存器写随机值读回
    r = b.rng
    for _ in range(300):
        a = r.choice([1, 2, 9, 17, 18, 19, 20, 24, 25, 26, 27, 28, 29, 30, 31, 0, 3, 5, 10, 11, 21, 40, 0x3FFFF, 60])
        await b.write(a, r.getrandbits(64) & ~(1 if a == 16 else 0))
        await b.cycle(rd=1, addr=a)
        await b.cycle(rd=1, addr=3)
    dut._log.info(f"cycles {b.cycles}, reads {b.reads}")


@cocotb.test()
async def test_random_runs(dut):
    b = await setup(dut, 2)
    r = b.rng
    for scen in range(250):
        filt, per, steps, zn, zw, gdir, gls, ils, vw = rand_cfg(r)
        src = 1 if r.random() < 0.15 else 0
        zclr = r.randrange(2)
        await b.write(1, src | (zclr << 1) | (filt << 8))
        await b.write(2, r.randrange(8))
        await b.write(9, vw)
        await b.write(17, steps)
        await b.write(18, per)
        await b.write(19, gdir | (zn << 8) | (zw << 24))
        if r.random() < 0.7:
            await b.write(20, r.randrange(4))
        for i in range(4):
            await b.write(24 + i, gls[i])
        for i in range(4):
            await b.write(28 + i, ils[i])
        if r.random() < 0.8:
            await b.write(8, r.choice([0, 0x7FFFFFFE, 0x80000001, M32, r.getrandbits(32)]) | (r.randrange(2) << 32))
        await b.write(16, 1)
        disturb = r.random() < 0.3
        for _ in range(4000):
            if disturb and r.random() < 0.08:
                a = r.choice([1, 2, 4, 6, 7, 8, 9, 16, 17, 18, 19, 20, 24, 28, 3, 0])
                if a == 1:
                    d = r.randrange(2) | (r.randrange(2) << 1) | (r.choice([0, 1, 2, filt]) << 8)
                else:
                    d = r.getrandbits(64)
                await b.write(a, d)
            else:
                await b.idle_read()
            if b.m.done and not b.m.busy and r.random() < 0.05:
                break
        # 读完所有比对值
        for a in [3, 4, 5, 6, 7, 10, 21, 20] + list(range(32, 48)):
            await b.cycle(rd=1, addr=a)
    dut._log.info(f"cycles {b.cycles}, reads {b.reads}")


@cocotb.test()
async def test_manual(dut):
    b = await setup(dut, 3)
    r = b.rng
    for scen in range(80):
        filt = r.choice([0, 0, 1, 2, 4])
        await b.write(1, 1 | (r.randrange(2) << 1) | (filt << 8))
        await b.write(9, r.choice([0, 3, 5, 17]))
        await b.write(2, r.randrange(8))
        await b.write(8, r.getrandbits(33))
        for _ in range(400):
            if r.random() < 0.3:
                await b.write(2, r.randrange(8))
            elif r.random() < 0.03:
                await b.write(r.choice([4, 6, 7, 16]), r.getrandbits(64))
            else:
                await b.idle_read()
    dut._log.info(f"cycles {b.cycles}, reads {b.reads}")


@cocotb.test()
async def test_wrap_and_long(dut):
    b = await setup(dut, 4)
    r = b.rng
    # 回绕、大 FILT、大 PER、窗口 16 个以上
    for (filt, per, steps, pos, gdir, vw) in [(0, 1, 10, 0x7FFFFFFC, 0, 3), (0, 1, 10, 0x80000003, 1, 3),
                                              (20, 25, 40, 5, 0, 30), (255, 260, 3, 0, 1, 200),
                                              (3, 7, 60, 0, 0, 11)]:
        await b.write(1, filt << 8)
        await b.write(9, vw)
        await b.write(17, steps)
        await b.write(18, per)
        await b.write(19, gdir)
        for i in range(8):
            await b.write(24 + i, 0)
        await b.write(8, pos | (1 << 32))
        await b.write(16, 1)
        n = 0
        while not (b.m.done and not b.m.busy) or n < 5:
            if b.m.done:
                n += 1
            await b.idle_read()
        for a in [3, 4, 5, 6, 7, 10, 11, 21] + list(range(32, 48)):
            await b.cycle(rd=1, addr=a)
    dut._log.info(f"cycles {b.cycles}, reads {b.reads}")
