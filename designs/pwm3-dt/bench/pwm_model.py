"""Builder 的逐拍参考模型（spec/architecture.md 第 3、4、5 节的直译），只用于 bench/，不证明任何需求。

Core.step(...) 是“沿 n”：参数是沿 n 采样到的输入，返回第 n 拍的输出。
Top.step(...) 是顶层的“沿 n”：参数是沿 n 采样到的总线输入，返回第 n 拍的 (rvalid, rdata)。
"""

from __future__ import annotations

OFF, HI, LO = 0, 1, 2
ID_VALUE = 0x5057_4D33_4454_0001
WAIT_LAST = 959


class Core:
    def __init__(self):
        self.reset()

    def reset(self):
        self.mode = 0
        self.K = 0
        self.aP = 0
        self.aC = [0, 0, 0]
        self.aD = 0
        self.hold = 0
        self.prev = [OFF] * 3
        self.runlen = [1] * 3
        self.H = [0] * 3
        self.L = [0] * 3
        self.zero = 0
        self.active = 0

    def outputs(self):
        return dict(h=sum(b << i for i, b in enumerate(self.H)), l=sum(b << i for i, b in enumerate(self.L)),
                    zero=self.zero, run=self.mode, active=self.active, act_period=self.aP,
                    act_cmp=self.aC[0] | (self.aC[1] << 16) | (self.aC[2] << 32), act_dead=self.aD)

    def step(self, en, estop, period, cmp, dead):
        pe_old = max(self.aP, 1)
        bnd = False
        if not en:
            self.mode = 0
            self.K = 0
        elif not self.mode:
            self.mode = 1
            bnd = True
        else:
            if self.K == 2 * pe_old - 1:
                bnd = True
            else:
                self.K += 1
        if bnd:
            self.K = 0
            self.aP = period
            self.aC = list(cmp)
            self.aD = dead
        self.hold = int(bool(estop) or (bool(self.hold) and not bnd))
        self.zero = int(bnd)
        self.active = int(self.mode and not self.hold)
        pe = max(self.aP, 1)
        t = self.K if self.K < pe else 2 * pe - 1 - self.K
        for i in range(3):
            if not self.active:
                r = OFF
            elif self.aC[i] >= pe or t + self.aC[i] >= pe:
                r = HI
            else:
                r = LO
            self.runlen[i] = min(self.runlen[i] + 1, 256) if r == self.prev[i] else 1
            self.prev[i] = r
            hc = r == HI and (self.H[i] or self.runlen[i] > self.aD)
            lc = r == LO and (self.L[i] or self.runlen[i] > self.aD)
            self.H[i] = int(hc and not lc and not estop)
            self.L[i] = int(lc and not hc and not estop)
        return self.outputs()


class Top:
    def __init__(self):
        self.core = Core()
        self.reset()

    def reset(self):
        self.core.reset()
        self.co = self.core.outputs()          # u_pwm 端口上第 n-1 拍的值
        self.en = 0
        self.estop = 0
        self.period = 0x3E8
        self.cmp = [0, 0, 0]
        self.dead = 0x10
        self.v = 0
        self.acc_h = [0] * 3
        self.acc_l = [0] * 3
        self.snap_h = [0] * 3
        self.snap_l = [0] * 3
        self.resv = 0
        self.last = [None] * 3
        self.gcnt = [0] * 3
        self.mingap = [0xFFFF] * 3
        self.ovl = [0] * 3
        self.periods = 0
        self.pend = 0
        self.wcnt = 0
        self.waddr = 0
        self.rvalid = 0
        self.rdata = 0

    def read_reg(self, a):
        co = self.co
        if a == 0x00:
            return ID_VALUE
        if a == 0x20:
            return self.en | (self.estop << 1)
        if a == 0x21:
            return self.period
        if 0x22 <= a <= 0x24:
            return self.cmp[a - 0x22]
        if a == 0x25:
            return self.dead
        if a == 0x26:
            return self.resv << 1
        if 0x30 <= a <= 0x32:
            return self.snap_h[a - 0x30]
        if 0x33 <= a <= 0x35:
            return self.snap_l[a - 0x33]
        if 0x38 <= a <= 0x3A:
            return self.mingap[a - 0x38]
        if 0x3C <= a <= 0x3E:
            return self.ovl[a - 0x3C]
        if a == 0x40:
            return (co["run"] | (int(co["run"] and not co["active"]) << 1) | (self.resv << 2)
                    | (co["h"] << 8) | (co["l"] << 12))
        if a == 0x41:
            return self.periods
        if a == 0x42:
            return co["act_period"] | (co["act_dead"] << 16)
        if a == 0x43:
            return co["act_cmp"]
        return 0

    def step(self, read=0, write=0, addr=0, wdata=0):
        co = self.co
        # 读
        rvalid, rdata = 0, self.rdata
        if self.pend:
            if self.wcnt == WAIT_LAST:
                rvalid, rdata = 1, self.waddr
                self.pend = 0
            else:
                self.wcnt += 1
        elif read:
            if 0x2000 <= addr <= 0x21FF:
                self.pend, self.wcnt, self.waddr = 1, 1, addr
            else:
                rvalid, rdata = 1, self.read_reg(addr)
        # 统计：处理 co（第 n-1 拍）
        H = [(co["h"] >> i) & 1 for i in range(3)]
        L = [(co["l"] >> i) & 1 for i in range(3)]
        if not co["run"]:
            self.v = 0
            self.acc_h = [0] * 3
            self.acc_l = [0] * 3
        elif co["zero"]:
            if self.v:
                self.snap_h = list(self.acc_h)
                self.snap_l = list(self.acc_l)
            self.acc_h = list(H)
            self.acc_l = list(L)
            self.v = 1
        else:
            self.acc_h = [a + b for a, b in zip(self.acc_h, H)]
            self.acc_l = [a + b for a, b in zip(self.acc_l, L)]
        wr_clear = write and addr == 0x26
        clr = (wr_clear and (wdata & 1)) or (self.resv and co["zero"])
        if wr_clear and (wdata & 2):
            self.resv = 1
        elif self.resv and co["zero"]:
            self.resv = 0
        for i in range(3):
            base = 0xFFFF if clr else self.mingap[i]
            g = None
            if not co["active"]:
                self.last[i] = None
            elif H[i] and not L[i]:
                if self.last[i] == "L":
                    g = self.gcnt[i]
                self.last[i] = "H"
                self.gcnt[i] = 0
            elif L[i] and not H[i]:
                if self.last[i] == "H":
                    g = self.gcnt[i]
                self.last[i] = "L"
                self.gcnt[i] = 0
            elif not H[i] and not L[i]:
                self.gcnt[i] = min(self.gcnt[i] + 1, 0xFFFE)
            else:
                self.last[i] = None
            self.mingap[i] = min(base, g) if g is not None else base
            ob = 0 if clr else self.ovl[i]
            self.ovl[i] = min(ob + 1, 0xFFFFFFFF) if (H[i] and L[i]) else ob
        if co["zero"]:
            self.periods = (self.periods + 1) & 0xFFFFFFFF
        # 核心：用沿前的主机寄存器
        self.co = self.core.step(self.en, self.estop, self.period, self.cmp, self.dead)
        # 主机写
        if write:
            if addr == 0x20:
                self.en, self.estop = wdata & 1, (wdata >> 1) & 1
            elif addr == 0x21:
                self.period = wdata & 0xFFFF
            elif 0x22 <= addr <= 0x24:
                self.cmp[addr - 0x22] = wdata & 0xFFFF
            elif addr == 0x25:
                self.dead = wdata & 0xFF
        self.rvalid, self.rdata = rvalid, rdata
        return rvalid, rdata


def self_check():
    """spec 3.5 的例 1、例 2 对模型本身的检查。"""
    c = Core()
    rows = {}
    for n in range(13):
        o = c.step(1, 0, 4, [1, 0, 4], 1)
        rows[n] = (c.K, o["zero"], o["active"], o["h"], o["l"])
    want = {0: (0, 1, 1, 0b000, 0b000), 1: (1, 0, 1, 0b100, 0b011), 2: (2, 0, 1, 0b100, 0b011),
            3: (3, 0, 1, 0b100, 0b010), 4: (4, 0, 1, 0b101, 0b010), 5: (5, 0, 1, 0b100, 0b010),
            6: (6, 0, 1, 0b100, 0b011), 7: (7, 0, 1, 0b100, 0b011), 8: (0, 1, 1, 0b100, 0b011),
            11: (3, 0, 1, 0b100, 0b010), 12: (4, 0, 1, 0b101, 0b010)}
    for n, w in want.items():
        assert rows[n] == w, (n, rows[n], w)
    # 例 2
    c = Core()
    per = []
    h = l_ = 0
    for n in range(200 * 4):
        o = c.step(1, 0, 100, [30, 0, 100], 5)
        if o["zero"] and n:
            per.append((h, l_))
            h = l_ = 0
        h += o["h"] & 1
        l_ += o["l"] & 1
    assert per[0] == (55, 130), per
    assert per[1] == (55, 135), per


if __name__ == "__main__":
    self_check()
    print("model ok")
