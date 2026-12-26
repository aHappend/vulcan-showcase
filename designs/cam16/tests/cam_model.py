"""cam16 的 Python 参考模型与随机操作生成器（Verifier 按合同与 spec/architecture.md §1-§4 写，不看 RTL）。

仿真测试（cam_bench.py 的总线台架）和板测向量生成程序（gen_board_vectors.py）共用这一份模型。
只用标准库。
"""
import random

ID_VALUE = 0x00000043414D3136
M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1
NENT = 16

(ID, KEY_MASK, VALUE, CMD, LOOKUP, RESULT, VALID, SEL, ENTRY_KM, ENTRY_V,
 WR_COUNT, INV_COUNT, LOOKUP_COUNT) = range(13)
NREG = 13
REG_NAMES = ["ID", "KEY_MASK", "VALUE", "CMD", "LOOKUP", "RESULT", "VALID", "SEL",
             "ENTRY_KM", "ENTRY_V", "WR_COUNT", "INV_COUNT", "LOOKUP_COUNT"]

OP_NOP0, OP_WRITE, OP_INV, OP_NOP3 = 0, 1, 2, 3
# CMD 中被忽略的位：[7:4] 和 [63:10]
CMD_JUNK = M64 ^ 0x30F


def reg_name(a):
    return REG_NAMES[a] if 0 <= a < NREG else f"reg{a}(未定义)"


def cmd_word(i, op, junk=0):
    return (i & 0xF) | ((op & 3) << 8) | (junk & CMD_JUNK)


def hits_of(entries, key):
    """命中项号列表（升序）。entries: [valid, key, mask, value] 的列表。"""
    return [i for i, e in enumerate(entries) if e[0] and ((e[1] ^ key) & e[2]) == 0]


def result_of(entries, key):
    h = hits_of(entries, key)
    if not h:
        return 0
    i = h[0]
    return entries[i][3] | (i << 32) | (1 << 40) | (len(h) << 48)


def decode_result(w):
    return (f"hit={(w >> 40) & 1} idx={(w >> 32) & 0xF} value={w & M32:#010x} "
            f"count={(w >> 48) & 0x1F} other_bits={w & ~(M32 | (0xF << 32) | (1 << 40) | (0x1F << 48)) & M64:#x}")


def describe(addr, w):
    if addr == RESULT:
        return decode_result(w)
    if addr == ENTRY_V:
        return f"valid={(w >> 32) & 1} value={w & M32:#010x} upper={w >> 33:#x}"
    if addr == ENTRY_KM:
        return f"mask={w >> 32:#010x} key={w & M32:#010x}"
    return f"{w:#x}"


class CamRegs:
    """寄存器级参考模型：read(a) 给出该沿之前的值，write(a, d) 是该沿生效的写。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.entries = [[0, 0, 0, 0] for _ in range(NENT)]  # valid, key, mask, value
        self.km = 0
        self.value = 0
        self.lkey = 0
        self.result = 0
        self.result_snapshot = None  # (key, 查找时的表) 仅用于报错信息
        self.sel = 0
        self.wr = 0
        self.inv = 0
        self.lk = 0

    def valid_bits(self):
        v = 0
        for i, e in enumerate(self.entries):
            if e[0]:
                v |= 1 << i
        return v

    def read(self, a):
        if a == ID:
            return ID_VALUE
        if a == KEY_MASK:
            return self.km
        if a == VALUE:
            return self.value
        if a == LOOKUP:
            return self.lkey
        if a == RESULT:
            return self.result
        if a == VALID:
            return self.valid_bits()
        if a == SEL:
            return self.sel
        if a == ENTRY_KM:
            e = self.entries[self.sel]
            return (e[2] << 32) | e[1]
        if a == ENTRY_V:
            e = self.entries[self.sel]
            return (e[0] << 32) | e[3]
        if a == WR_COUNT:
            return self.wr
        if a == INV_COUNT:
            return self.inv
        if a == LOOKUP_COUNT:
            return self.lk
        return 0  # CMD 读 0，13..262143 读 0

    def write(self, a, d):
        d &= M64
        if a == KEY_MASK:
            self.km = d
        elif a == VALUE:
            self.value = d & M32
        elif a == CMD:
            i = d & 0xF
            op = (d >> 8) & 3
            if op == OP_WRITE:
                self.entries[i] = [1, self.km & M32, self.km >> 32, self.value]
                self.wr = (self.wr + 1) & M32
            elif op == OP_INV:
                self.entries[i][0] = 0
                self.inv = (self.inv + 1) & M32
        elif a == LOOKUP:
            self.lkey = d & M32
            self.result = result_of(self.entries, self.lkey)
            self.result_snapshot = (self.lkey, tuple(tuple(e) for e in self.entries))
            self.lk = (self.lk + 1) & M32
        elif a == SEL:
            self.sel = d & 0xF
        # 其余（只读寄存器、未定义下标）忽略

    def table_text(self, entries=None):
        ents = self.entries if entries is None else entries
        return "; ".join(f"[{i}] v={e[0]} k={e[1]:#010x} m={e[2]:#010x} val={e[3]:#010x}"
                         for i, e in enumerate(ents))


class OpStream:
    """随机操作流：写入、失效、查找（随机 / 命中 / 多项命中 / 全不命中），自带一份 CamRegs 跟踪表。

    每个操作是 dict：kind ('wr' | 'inv' | 'lk')，entry（写入/失效的项号），writes [(addr, data), ...]
    （写入不含 SEL，由调用者另加），lk 的 key、hits（命中数）、cls（'multi' | 'miss' | 'hit' | 'rand'）。
    """

    def __init__(self, rng, p_lookup=0.55, p_inv=0.4, w_multi=0.2, w_miss=0.2, w_hit=0.3,
                 p_wild=0.03, nbases=4, junk=True):
        self.rng = rng
        self.m = CamRegs()
        self.p_lookup = p_lookup
        self.p_inv = p_inv
        self.w_multi = w_multi
        self.w_miss = w_miss
        self.w_hit = w_hit
        self.p_wild = p_wild
        self.bases = [rng.getrandbits(32) for _ in range(nbases)]
        self.junk = junk
        self.stale_misses = 0  # 查找键会命中某个无效项的旧内容、但全不命中的次数

    # ---- 表内容 ----
    def gen_mask(self):
        r = self.rng.random()
        if r < self.p_wild:
            return 0
        r = self.rng.random()
        if r < 0.25:
            return M32
        if r < 0.62:
            n = self.rng.randint(1, 31)
            return (M32 << (32 - n)) & M32  # 高 n 位
        if r < 0.72:
            n = self.rng.randint(1, 31)
            return (1 << n) - 1  # 低 n 位
        if r < 0.85:
            return self.rng.getrandbits(32) & self.rng.getrandbits(32) | 1 << self.rng.randrange(32)
        return self.rng.getrandbits(32) | 1 << self.rng.randrange(32)

    def gen_key(self):
        if self.rng.random() < 0.7:
            b = self.rng.choice(self.bases)
            return b ^ (self.rng.getrandbits(32) & ((1 << self.rng.randint(0, 20)) - 1))
        return self.rng.getrandbits(32)

    def j32(self):
        return (self.rng.getrandbits(32) << 32) if self.junk else 0

    def jcmd(self):
        return self.rng.getrandbits(64) if self.junk else 0

    def _apply(self, op):
        for a, d in op["writes"]:
            self.m.write(a, d)
        return op

    def op_write(self, i=None, key=None, mask=None, value=None):
        if i is None:
            i = self.rng.randrange(NENT)
        key = self.gen_key() if key is None else key
        mask = self.gen_mask() if mask is None else mask
        value = self.rng.getrandbits(32) if value is None else value
        op = {"kind": "wr", "entry": i,
              "writes": [(KEY_MASK, (mask << 32) | key), (VALUE, value | self.j32()),
                         (CMD, cmd_word(i, OP_WRITE, self.jcmd()))]}
        return self._apply(op)

    def op_inv(self, i=None):
        if i is None:
            i = self.rng.randrange(NENT)
        op = {"kind": "inv", "entry": i, "writes": [(CMD, cmd_word(i, OP_INV, self.jcmd()))]}
        return self._apply(op)

    def op_lookup(self, key, cls):
        h = hits_of(self.m.entries, key)
        op = {"kind": "lk", "key": key, "hits": len(h), "cls": cls,
              "writes": [(LOOKUP, key | self.j32())]}
        return self._apply(op)

    # ---- 查找键 ----
    def valid_idx(self):
        return [i for i, e in enumerate(self.m.entries) if e[0]]

    def key_hit(self):
        v = self.valid_idx()
        if not v:
            return None
        e = self.m.entries[self.rng.choice(v)]
        return e[1] ^ (self.rng.getrandbits(32) & ~e[2] & M32)

    def key_multi(self):
        v = self.valid_idx()
        self.rng.shuffle(v)
        ents = self.m.entries
        for a in range(len(v)):
            F = ents[v[a]][2]
            K = ents[v[a]][1] & F
            n = 1
            want = self.rng.choice([2, 2, 3, 4, 16])
            for b in v[a + 1:]:
                kb, mb = ents[b][1], ents[b][2]
                if ((K ^ kb) & F & mb) == 0:
                    K |= kb & mb & ~F
                    F |= mb
                    n += 1
                    if n >= want:
                        break
            if n >= 2:
                return K | (self.rng.getrandbits(32) & ~F & M32)
        return None

    def key_miss(self):
        ents = self.m.entries
        v = self.valid_idx()
        inv = [i for i, e in enumerate(ents) if not e[0]]
        for _ in range(64):
            r = self.rng.random()
            if r < 0.5 and v:
                e = ents[self.rng.choice(v)]
                if e[2] == 0:
                    continue
                bits = [b for b in range(32) if (e[2] >> b) & 1]
                k = (e[1] ^ (self.rng.getrandbits(32) & ~e[2] & M32)) ^ (1 << self.rng.choice(bits))
            elif r < 0.7 and inv:
                e = ents[self.rng.choice(inv)]
                k = e[1] ^ (self.rng.getrandbits(32) & ~e[2] & M32)
            else:
                k = self.gen_key() if self.rng.random() < 0.5 else self.rng.getrandbits(32)
            if not hits_of(ents, k):
                if any(((e[1] ^ k) & e[2]) == 0 for e in ents if not e[0]):
                    self.stale_misses += 1
                return k
        return None

    def most_general_valid(self):
        v = self.valid_idx()
        return min(v, key=lambda i: bin(self.m.entries[i][2]).count("1"))

    # ---- 下一个操作 ----
    def next(self, kind=None):
        rng = self.rng
        if kind is None:
            if rng.random() < self.p_lookup:
                r = rng.random()  # 剩下的概率（1 - 三者之和）是随机键
                if r < self.w_multi:
                    kind = "multi"
                elif r < self.w_multi + self.w_miss:
                    kind = "miss"
                elif r < self.w_multi + self.w_miss + self.w_hit:
                    kind = "hit"
                else:
                    kind = "rand"
            else:
                kind = "inv" if rng.random() < self.p_inv else "wr"
        if kind == "wr":
            return self.op_write()
        if kind == "inv":
            return self.op_inv()
        if kind == "rand":
            return self.op_lookup(self.gen_key() if rng.random() < 0.6 else rng.getrandbits(32), "rand")
        if kind == "hit":
            k = self.key_hit()
            if k is None:
                return self.op_write()
            return self.op_lookup(k, "hit")
        if kind == "multi":
            k = self.key_multi()
            if k is None:
                v = self.valid_idx()
                if not v:
                    return self.op_write()
                j = rng.choice(v)
                e = self.m.entries[j]
                # 写一项与第 j 项相容的（同键、掩码是其子集），下次就能多项命中
                return self.op_write(key=e[1], mask=e[2] & rng.getrandbits(32))
            return self.op_lookup(k, "multi")
        if kind == "miss":
            k = self.key_miss()
            if k is None:
                return self.op_inv(self.most_general_valid())
            return self.op_lookup(k, "miss")
        raise ValueError(kind)


def selftest():
    """模型自查：几条手算的结果。"""
    m = CamRegs()
    assert m.read(ID) == 0x43414D3136
    m.write(KEY_MASK, (0xFFFF0000 << 32) | 0x12340000)
    m.write(VALUE, 0xDEADBEEF | (0x55 << 32))
    m.write(CMD, cmd_word(3, OP_WRITE))
    m.write(LOOKUP, 0x1234ABCD | (7 << 32))
    assert m.read(RESULT) == 0xDEADBEEF | (3 << 32) | (1 << 40) | (1 << 48), hex(m.read(RESULT))
    assert m.read(LOOKUP) == 0x1234ABCD
    m.write(KEY_MASK, 0)
    m.write(VALUE, 7)
    m.write(CMD, cmd_word(9, OP_WRITE))
    m.write(LOOKUP, 0x12340000)
    assert m.read(RESULT) == 0xDEADBEEF | (3 << 32) | (1 << 40) | (2 << 48)
    m.write(LOOKUP, 0x99999999)
    assert m.read(RESULT) == 7 | (9 << 32) | (1 << 40) | (1 << 48)
    m.write(CMD, cmd_word(9, OP_INV))
    assert m.read(RESULT) == 7 | (9 << 32) | (1 << 40) | (1 << 48)  # RESULT 保持
    m.write(LOOKUP, 0x99999999)
    assert m.read(RESULT) == 0
    m.write(SEL, 9 | (1 << 40))
    assert m.read(SEL) == 9 and m.read(ENTRY_V) == 7 and m.read(ENTRY_KM) == 0
    assert (m.wr, m.inv, m.lk) == (2, 1, 4)
    m.write(CMD, cmd_word(9, OP_NOP3))
    m.write(CMD, cmd_word(9, OP_NOP0))
    assert (m.wr, m.inv, m.lk) == (2, 1, 4)
    assert m.read(VALUE) == 7 and m.read(CMD) == 0 and m.read(13) == 0


selftest()
