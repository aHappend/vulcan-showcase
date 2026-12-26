"""plru8 的 Python 参考模型（Verifier 按合同定义自己写，不读 RTL）。

合同（第 1 版）的替换规则：每组 7 位状态，对应二叉树节点 1..7，状态第 j-1 位存节点 j；
节点 1 是根，节点 j 的子节点是 2j 和 2j+1，第 w 路是叶子 8+w。初始和清除后 7 位全为 0。
- 替换路号：从根往下，节点位为 0 走 2j，为 1 走 2j+1，到达的叶子 8+w 就是第 w 路。
- 访问第 w 路：路径上每个节点改成指向远离 w 的一侧（w 在左子树就置 1，在右子树就置 0）。
- 读替换路号和读状态都不改变状态。

寄存器表按 spec/architecture.md 第 4 节，读写的同拍规则按第 5 节（读取写之前的值）。
本模块在导入时自检：合同的例子、用户确认的序列 0,4,2,6,1,5,3,7（写死，不由模型算出），
以及与 spec 第 3 节位级公式的 128 x 8 穷举交叉核对。
"""

NSETS = 64
MASK64 = (1 << 64) - 1

# 用户确认过的独立期望值（合同 SEQ8）：清零组连续 8 次“读 victim、再访问它”读出的值，第 9 次为 0。写死。
SEQ8 = (0, 4, 2, 6, 1, 5, 3, 7)
SEQ8_NINTH = 0

ID_VALUE = 0x0000_0000_504C_5238  # ASCII "PLR8"

A_ID = 0x000
A_ACCESS = 0x001
A_SEL = 0x002
A_REPL_SEL = 0x003
A_STATE_SEL = 0x004
A_CLEAR = 0x005
A_ACCESS_COUNT = 0x006
A_CLEAR_COUNT = 0x007
A_REPL0 = 0x040
A_STATE0 = 0x080

ADDR_BITS = 18
DEFINED = frozenset(list(range(0, 8)) + list(range(A_REPL0, A_REPL0 + NSETS))
                    + list(range(A_STATE0, A_STATE0 + NSETS)))
# 只读或只写、写入无效果的已定义地址（写 RO 寄存器不得改变任何状态）
RO_ADDRS = tuple([A_ID, A_REPL_SEL, A_STATE_SEL, A_ACCESS_COUNT, A_CLEAR_COUNT]
                 + list(range(A_REPL0, A_REPL0 + NSETS)) + list(range(A_STATE0, A_STATE0 + NSETS)))


def victim(s):
    """从根往下走：位 0 走左（2j），位 1 走右（2j+1），到叶子 8+w。"""
    node = 1
    while node < 8:
        node = 2 * node + ((s >> (node - 1)) & 1)
    return node - 8


def access(s, w):
    """访问第 w 路：路径上每个节点指向远离 w 的一侧（w 在左子树置 1，在右子树置 0）。"""
    leaf = 8 + w
    for depth in (3, 2, 1):
        node = leaf >> depth          # 路径上的祖先节点（1、2..3、4..7）
        child = leaf >> (depth - 1)   # w 所在的那个子节点
        if child == 2 * node:
            s |= 1 << (node - 1)
        else:
            s &= ~(1 << (node - 1))
    return s & 0x7F


def _spec_victim(s):
    w2 = s & 1
    w1 = (s >> 1) & 1 if w2 == 0 else (s >> 2) & 1
    n = 4 + 2 * w2 + w1
    w0 = (s >> (n - 1)) & 1
    return (w2 << 2) | (w1 << 1) | w0


def _spec_access(s, w):
    w2, w1, w0 = (w >> 2) & 1, (w >> 1) & 1, w & 1
    def setb(x, i, v):
        return (x & ~(1 << i)) | (v << i)
    s = setb(s, 0, 1 - w2)
    s = setb(s, 1 + w2, 1 - w1)
    s = setb(s, 3 + 2 * w2 + w1, 1 - w0)
    return s


def _selfcheck():
    assert access(0, 0) == 0x0B and victim(0x0B) == 4, "合同/spec 的例子：清零后访问第 0 路 -> 0x0B，victim 4"
    s, seen = 0, []
    for _ in range(8):
        v = victim(s)
        seen.append(v)
        s = access(s, v)
    assert tuple(seen) == SEQ8 and victim(s) == SEQ8_NINTH, f"模型序列 {seen}，用户确认的是 {SEQ8}"
    for s in range(128):
        assert victim(s) == _spec_victim(s), f"victim({s:#x})"
        for w in range(8):
            t = access(s, w)
            assert t == _spec_access(s, w), f"access({s:#x},{w})"
            assert victim(t) != w, "刚访问的路不能是替换对象"
            # 路径外的 4 个节点不变
            leaf = 8 + w
            path = {leaf >> 3, leaf >> 2, leaf >> 1}
            for j in range(1, 8):
                if j not in path:
                    assert (s >> (j - 1)) & 1 == (t >> (j - 1)) & 1


_selfcheck()


def regname(a):
    if a == A_ID:
        return "ID"
    if a == A_ACCESS:
        return "ACCESS"
    if a == A_SEL:
        return "SEL"
    if a == A_REPL_SEL:
        return "REPL_SEL"
    if a == A_STATE_SEL:
        return "STATE_SEL"
    if a == A_CLEAR:
        return "CLEAR"
    if a == A_ACCESS_COUNT:
        return "ACCESS_COUNT"
    if a == A_CLEAR_COUNT:
        return "CLEAR_COUNT"
    if A_REPL0 <= a < A_REPL0 + NSETS:
        return f"REPL[{a - A_REPL0}]"
    if A_STATE0 <= a < A_STATE0 + NSETS:
        return f"STATE[{a - A_STATE0}]"
    return f"undefined@{a:#07x}"


def access_wdata(s, w, junk=0):
    """ACCESS 写的 wdata：[5:0] 组号，[10:8] 路号，其余位放 junk（spec：写入时忽略）。"""
    return (junk & MASK64 & ~0x73F) | ((w & 7) << 8) | (s & 0x3F)


class Plru8Regs:
    """整个 role 的寄存器镜像（spec 第 4 节）。read() 不改变任何状态。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.state = [0] * NSETS
        self.sel = 0
        self.last = 0
        self.acount = 0
        self.ccount = 0

    def read(self, a):
        if a == A_ID:
            return ID_VALUE
        if a == A_ACCESS:
            return self.last
        if a == A_SEL:
            return self.sel
        if a == A_REPL_SEL:
            return victim(self.state[self.sel])
        if a == A_STATE_SEL:
            return self.state[self.sel]
        if a == A_ACCESS_COUNT:
            return self.acount
        if a == A_CLEAR_COUNT:
            return self.ccount
        if A_REPL0 <= a < A_REPL0 + NSETS:
            return victim(self.state[a - A_REPL0])
        if A_STATE0 <= a < A_STATE0 + NSETS:
            return self.state[a - A_STATE0]
        return 0  # CLEAR（WO）和未定义地址读 0

    def write(self, a, d):
        if a == A_ACCESS:
            s, w = d & 0x3F, (d >> 8) & 7
            self.state[s] = access(self.state[s], w)
            self.last = (w << 8) | s
            self.acount = (self.acount + 1) & MASK64
        elif a == A_SEL:
            self.sel = d & 0x3F
        elif a == A_CLEAR:
            self.state = [0] * NSETS
            self.ccount = (self.ccount + 1) & MASK64
        # 其余地址（RO、未定义）写入无效果

    def describe(self, a):
        if A_REPL0 <= a < A_REPL0 + NSETS or A_STATE0 <= a < A_STATE0 + NSETS:
            s = (a - A_REPL0) if a < A_STATE0 else (a - A_STATE0)
            return f"model: set {s} state={self.state[s]:#04x} victim={victim(self.state[s])}"
        if a in (A_REPL_SEL, A_STATE_SEL):
            s = self.sel
            return f"model: SEL={s}, set {s} state={self.state[s]:#04x} victim={victim(self.state[s])}"
        return (f"model: SEL={self.sel} ACCESS={self.last:#x} ACCESS_COUNT={self.acount} "
                f"CLEAR_COUNT={self.ccount}")

    def nonzero_sets(self):
        return sum(1 for x in self.state if x)
