"""prbs_gen 的 Python 参考模型。

按合同 Conventions 和 spec/architecture.md 第 1、3、4、6、7 节写，不依赖 RTL：
- 序列 s[n] = s[n-M] xor s[n-N]；线上的位 = s xor INV；64 位字 bit 0 最早。
- 状态（种子、GEN_STATE、检查器 PS）是 N 位，bit k = s[n0 + k - N]，bit 0 最旧，未取反。
- 一次算 M 位（M 是短抽头，接下来的 M 位只依赖已知位），见 knowledge:orders/20261225-9b103e/verifier.md。
- Checker 照 spec 第 6 节的规则逐字实现；Mirror 是整个 role 可见状态的镜像（走字、注入、检查器、标志）。
"""

POLYS = {0: (7, 6, 0), 1: (15, 14, 1), 2: (23, 18, 1), 3: (31, 28, 1)}
NAMES = {0: "PRBS7", 1: "PRBS15", 2: "PRBS23", 3: "PRBS31"}
M64 = (1 << 64) - 1
M32 = (1 << 32) - 1
SEED_MASK = (1 << 31) - 1
ANCHORS = {0: 0x70BE57344F143040, 1: 0xF0FFEBFFCFFFBFFF, 2: 0xF83FC00FFF83FFFF, 3: 0xC0FFFFFF8FFFFFFF}


def nbits(p):
    return POLYS[p][0]


def smask(p):
    return (1 << POLYS[p][0]) - 1


def inv_mask(p):
    return M64 if POLYS[p][2] else 0


def raw_word(p, state):
    """从状态 state 出发产生 64 个未取反的位：返回 (未取反的字, 走完之后的状态)。"""
    n, m, _ = POLYS[p]
    buf = state & ((1 << n) - 1)
    length = n
    end = n + 64
    while length < end:
        a = m if m < end - length else end - length
        new = ((buf >> (length - m)) ^ (buf >> (length - n))) & ((1 << a) - 1)
        buf |= new << length
        length += a
    return (buf >> n) & M64, buf >> 64


def words_from(p, state, count):
    """从 state 起的 count 个线上的字（已取反），以及之后的状态。"""
    inv = inv_mask(p)
    out = []
    for _ in range(count):
        w, state = raw_word(p, state)
        out.append(w ^ inv)
    return out, state


def _apply(cols, x):
    r = 0
    k = 0
    while x:
        if x & 1:
            r ^= cols[k]
        x >>= 1
        k += 1
    return r


_MAPS = {}


def advance(p, state, nwords):
    """状态走 nwords 个字之后的值（GF(2) 上一字映射的幂，适合 2^24 以上的走字）。"""
    if p not in _MAPS:
        _MAPS[p] = [raw_word(p, 1 << k)[1] for k in range(nbits(p))]
    cols = _MAPS[p]
    res = state & smask(p)
    while nwords:
        if nwords & 1:
            res = _apply(cols, res)
        cols = [_apply(cols, c) for c in cols]
        nwords >>= 1
    return res


def popcount(x):
    return bin(x).count("1")


class Checker:
    """spec 第 6 节的检查器，逐字。"""

    def __init__(self, p=0):
        self.err = 0
        self.words = 0
        self.set_poly(p)

    def set_poly(self, p):
        self.p = p & 3
        self.n = nbits(self.p)
        self.inv = inv_mask(self.p)
        self.resync()

    def resync(self):
        self.lock = 0
        self.cand = 0
        self.bad = 0
        self.ps = 0

    def feed(self, r):
        d = r ^ self.inv
        if not self.lock:
            if self.cand:
                pw, nxt = raw_word(self.p, self.ps)
                if d == pw:
                    self.lock = 1
                    self.ps = nxt
                    self.bad = 0
                    return
            tail = d >> (64 - self.n)
            if tail:
                self.cand = 1
                self.ps = tail
            else:
                self.cand = 0
            return
        pw, nxt = raw_word(self.p, self.ps)
        e = popcount(d ^ pw)
        self.ps = nxt
        self.err = min(self.err + e, M32)
        self.words = (self.words + 1) & M32
        if e > 16:
            self.bad += 1
            if self.bad == 4:
                self.lock = 0
                self.cand = 0
                self.bad = 0
        else:
            self.bad = 0


# 寄存器索引（spec 第 3 节）
ID, GEN_CFG, GEN_SEED, GEN_STATE, WALK_N, GEN_WORDS, STATUS, CMD, ABORT = range(9)
CHK_CFG, ERR_CNT, CHK_WORDS, CAP_COUNT = 0x009, 0x00A, 0x00B, 0x00C
INJ_K, INJ_MASK, CAP, CAPX = 0x100, 0x140, 0x200, 0x400
ST_BUSY, ST_DONE, ST_WRIGN, ST_LOCK, ST_ABORTED = 1, 2, 4, 8, 16
CMD_RESYNC, CMD_CLR_CNT, CMD_CLR_FLAGS, CMD_INJ_CLEAR = 1, 2, 4, 8
ID_VALUE = 0x5052425300000002
REG_NAMES = {ID: "ID", GEN_CFG: "GEN_CFG", GEN_SEED: "GEN_SEED", GEN_STATE: "GEN_STATE", WALK_N: "WALK_N",
             GEN_WORDS: "GEN_WORDS", STATUS: "STATUS", CMD: "CMD", ABORT: "ABORT", CHK_CFG: "CHK_CFG",
             ERR_CNT: "ERR_CNT", CHK_WORDS: "CHK_WORDS", CAP_COUNT: "CAP_COUNT"}


def reg_name(a):
    if a in REG_NAMES:
        return REG_NAMES[a]
    if INJ_K <= a < INJ_K + 64:
        return f"INJ_K[{a - INJ_K}]"
    if INJ_MASK <= a < INJ_MASK + 64:
        return f"INJ_MASK[{a - INJ_MASK}]"
    if CAP <= a < CAP + 512:
        return f"CAP[{a - CAP}]"
    if CAPX <= a < CAPX + 512:
        return f"CAPX[{a - CAPX}]"
    return f"0x{a:05x}"


class Mirror:
    """role 的可见状态，busy=0 时被接受的写和完整的走字（含 ABORT 截短）。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.gen_p = 0
        self.seed = SEED_MASK
        self.state = smask(0)
        self.walk_n = 0
        self.gen_words = 0
        self.chk = Checker(0)
        self.inj_k = [0] * 64
        self.inj_m = [0] * 64
        self.cap = []
        self.capx = []
        self.done = 0
        self.aborted = 0
        self.wrign = 0
        self.fast_ok = True

    # 被接受的写（busy=0）
    def write(self, a, v):
        v &= M64
        if a == GEN_CFG:
            self.gen_p = v & 3
            self.state = self.seed & smask(self.gen_p)
        elif a == GEN_SEED:
            self.seed = v & SEED_MASK
            self.state = self.seed & smask(self.gen_p)
        elif a == CHK_CFG:
            self.chk.set_poly(v & 3)
        elif a == ERR_CNT:
            self.chk.err = v & M32
        elif a == CMD:
            if v & CMD_RESYNC:
                self.chk.resync()
            if v & CMD_CLR_CNT:
                self.chk.err = 0
                self.chk.words = 0
            if v & CMD_CLR_FLAGS:
                self.wrign = 0
            if v & CMD_INJ_CLEAR:
                self.inj_k = [0] * 64
                self.inj_m = [0] * 64
        elif INJ_K <= a < INJ_K + 64:
            self.inj_k[a - INJ_K] = v & ((1 << 33) - 1)
        elif INJ_MASK <= a < INJ_MASK + 64:
            self.inj_m[a - INJ_MASK] = v
        elif a == WALK_N:
            raise ValueError("WALK_N 用 walk()")

    def merged(self, produced):
        """{k: 合并后的掩码}，只含 valid=1 且 k < produced 的项。"""
        out = {}
        for e in range(64):
            kv = self.inj_k[e]
            if kv >> 32 & 1:
                k = kv & M32
                if k < produced:
                    out[k] = out.get(k, 0) ^ self.inj_m[e]
        return out

    def walk(self, n, produced=None):
        """走 n 个字（n >= 1）；produced 给出被 ABORT 截短后实际产生的字数。返回这次的线上字（≤ 采集上限时全部）。"""
        n &= M32
        assert n >= 1
        k_total = n if produced is None else produced
        assert 1 <= k_total <= n
        self.walk_n = n
        inj = self.merged(k_total)
        p = self.gen_p
        inv = inv_mask(p)
        chk = self.chk
        # 长走字的快速路径：采集之后、两次注入之间的一段没有注入的字，若检查器与发生器同多项式、已锁定且对齐，
        # 这些字都正确：状态直接跳，CHK_WORDS 加段长，bad 清 0（与逐字喂检查器的结果相同）
        fast = k_total > 20000 and self.fast_ok
        ks = sorted(k for k in inj if k >= 512)
        cap = []
        capx = []
        state = self.state
        i = 0
        ki = 0
        while i < k_total:
            if fast and i >= 512 and chk.lock and chk.p == p and chk.ps == state:
                while ki < len(ks) and ks[ki] < i:
                    ki += 1
                nxt = ks[ki] if ki < len(ks) else k_total
                gap = nxt - i
                if gap > 64:
                    state = advance(p, state, gap)
                    chk.ps = state
                    chk.words = (chk.words + gap) & M32
                    chk.bad = 0
                    i = nxt
                    continue
            w, state = raw_word(p, state)
            w ^= inv
            x = w ^ inj.get(i, 0)
            if i < 512:
                cap.append(w)
                capx.append(x)
            chk.feed(x)
            i += 1
        self.state = state
        self.gen_words = k_total
        self.cap = cap
        self.capx = capx
        self.done = 1
        self.aborted = 1 if k_total < n else 0
        return cap

    def status(self):
        return (self.done * ST_DONE) | (self.wrign * ST_WRIGN) | (self.chk.lock * ST_LOCK) | (self.aborted * ST_ABORTED)

    def reg(self, a):
        """busy=0 时寄存器 a 应读到的值。"""
        if a == ID:
            return ID_VALUE
        if a == GEN_CFG:
            return self.gen_p
        if a == GEN_SEED:
            return self.seed
        if a == GEN_STATE:
            return self.state
        if a == WALK_N:
            return self.walk_n
        if a == GEN_WORDS:
            return self.gen_words
        if a == STATUS:
            return self.status()
        if a in (CMD, ABORT):
            return 0
        if a == CHK_CFG:
            return self.chk.p
        if a == ERR_CNT:
            return self.chk.err
        if a == CHK_WORDS:
            return self.chk.words
        if a == CAP_COUNT:
            return len(self.cap)
        if INJ_K <= a < INJ_K + 64:
            return self.inj_k[a - INJ_K]
        if INJ_MASK <= a < INJ_MASK + 64:
            return self.inj_m[a - INJ_MASK]
        if CAP <= a < CAP + 512:
            i = a - CAP
            return self.cap[i] if i < len(self.cap) else 0
        if CAPX <= a < CAPX + 512:
            i = a - CAPX
            return self.capx[i] if i < len(self.capx) else 0
        return 0


def _selfcheck():
    for p, want in ANCHORS.items():
        got = words_from(p, smask(p), 1)[0][0]
        assert got == want, f"模型锚点 {NAMES[p]}: {got:#x} != {want:#x}"
    w = words_from(1, smask(1), 1)[0][0]
    assert "".join(str(w >> b & 1) for b in range(20)) == "11111111111111011111"
    assert words_from(0, 0, 2)[0] == [0, 0]
    for p in (1, 2, 3):
        assert words_from(p, 0, 2)[0] == [M64, M64]
    # 走完一个字后状态 = 未取反字的 [63:64-N]
    for p in range(4):
        n = nbits(p)
        rw, st = raw_word(p, 0x5A5A5A5A & smask(p))
        assert st == rw >> (64 - n)
    # PRBS7 周期
    assert words_from(0, 0x7F, 127)[1] == 0x7F
    # 跳步与逐字一致
    for p in range(4):
        s0 = 0x1234567 & smask(p) or 1
        assert advance(p, s0, 1000) == words_from(p, s0, 1000)[1]


_selfcheck()
