"""用 irq_model 生成板测向量 tests/board_vectors.json（spec §11、合同 BOARD/BOARD_SIZE 的假设）。

做法：把每组的访问按板子的顺序（delta 读 BUS_COUNT → 写 → 读 → delta 读 → status 读）送进逐拍模型，
相邻访问之间空 GAP 拍（板子的主机相隔几百拍，mcp__vulcan__board_replay 默认 16 拍）。期望值取模型的读回值。
spec §11（修订，依据 [engine job]）要求板上每个比较的读的原始值在 3 遍之间逐位相同，所以：
  - 板上只对 mtime 做 64 位整写，写入值 W 的低 32 位 ≤ 2^31（100 MHz 下高半字至少 21.4 s 不进位；
    一遍约 5.7 万次访问，每遍开头重写 W，主机每次访问 300 µs 以内都不会进位）；
    读 mtime 只用 4 字节读高半字（0x0200_BFFC），按 [W>>32, (W+2^40)>>32] 的范围比较，读到的原始值就是 W>>32；
    不安排 64 位 mtime 读和低半字读。
  - mtimecmp 只选 MTIP 能确定的值（mtimecmp ≤ W 为 1，mtimecmp > W + 2^40 为 0）；mtime、mtimecmp 的每次写（含半写）之后
    MTIP 都必须能确定，IRQ_STATUS 不用掩码。
  - 每组至少一次 BUS_DATA 访问，并带 BUS_COUNT 的 delta：什么都不做的板子 delta 为 0，每组都能失败。
  - 每组里每个索引只读一次，写全部排在读前面，每组至多一次 BUS_DATA 读。
  - 每一遍的最后几组把 PLIC/CLINT 恢复到复位状态（线全低、claim 到 0、complete 1..16、寄存器清 0、mtimecmp 全 1），
    第一组写 mtime：每一遍从同一个状态开始，3 遍的期望相同。
  - 期望不依赖主机节奏（§11 修订，依据 [engine job] 的 posted 重放）：每组写完先读 ID（索引 0）和未定义索引 7
    两个间隔读，再读被检查的寄存器（主机每次读等 T+8 的应答，被检查的读至少在最后一次写后约 18 拍）；组内 BUS_DATA 写之后
    若还有写，插 7 次只读 ID 的写，下一次写至少在 T+8（A-6 的占用期之后）。
生成器自检：上面每条都断言；按 PACINGS 的 4 种节奏（含写后 0 空拍的 posted 节奏）各生成一次，文件必须逐字节相同；
再用新的模型按这 4 种节奏把文件连跑 3 遍，每个比较的读的原始值都必须等于文件里的期望字，delta 都必须相符。

用法：python3 tests/gen_board_vectors.py [输出文件]        生成
      python3 tests/gen_board_vectors.py --check 文件       重新生成并逐字节比较
"""

import json
import random
import sys

from irq_model import (
    IrqCtrlModel, classify, MASK32, MASK64, IDX_ID, IDX_BUS_ADDR, IDX_BUS_SIZE, IDX_BUS_DATA, IDX_IRQ_LINES,
    IDX_IRQ_STATUS, IDX_BUS_COUNT, ID_VALUE, SRC_MASK, ST_MTIP, NSRC,
    A_MSIP, A_MTIMECMP, A_MTIMECMP_HI, A_MTIME, A_MTIME_HI, A_PENDING, A_ENABLE, A_THRESHOLD, A_CLAIM,
    CLINT_BASE, PLIC_BASE, a_prio,
)

SEED = 20261225
N_GROUPS = 6000           # 每遍的组数（含开头和收尾）
RUNS = 3
SPAN = 1 << 40            # 板上 mtime 范围的宽度（100 MHz 下约 3 小时）
W_MAX = MASK64 - (1 << 41)
LO_MAX = 1 << 31          # 写 mtime 的低 32 位上限：高半字在板测期间不进位
STATUS = {"IRQ_STATUS": IDX_IRQ_STATUS, "BUS_COUNT": IDX_BUS_COUNT, "IRQ_LINES": IDX_IRQ_LINES,
          "BUS_ADDR": IDX_BUS_ADDR}
SHELL_IDX = range(0x1FF00, 0x20000)      # 留给 shell 的索引，板测不碰
IDX_UNDEF = 7             # 未定义索引：读 0
READ_WAIT = 8             # 读在选通拍 T 之后、拍 T+8 应答（A-1）


def hx(v):
    return f"0x{v:x}"


SPACER_READS = [(IDX_ID, "exact"), (IDX_UNDEF, "exact")]   # §11：写完之后先读的两个间隔读
PAD_WRITES = 7            # 组内 BUS_DATA 写之后若还有写：先写 7 次只读的 ID，后面的写至少在 T+8 才到（A-6）
PACINGS = ((16, 16), (301, 301), (16, 0), (0, 0))   # (读应答后的空拍, 写之后的空拍)：0 是 posted 写紧跟下一次访问


class Gen:
    def __init__(self, gap, wgap=None, seed=SEED):
        self.gap = gap
        self.wgap = gap if wgap is None else wgap
        self.rng = random.Random(seed)
        self.m = IrqCtrlModel()
        self.m.step(rst_n=0)          # 镜像加载时的复位
        self.m.idle(5000)
        self.mt_lo = None             # 本遍最后一次 64 位整写进 mtime 的值
        self.groups = []
        self.stats = {}
        self.half_fallback = 0

    # ---------------------------------------------------------------- 模型上的访问
    def _w(self, idx, v):
        self.m.step(write=1, addr=idx, wdata=v & MASK64)
        self.m.idle(self.wgap)            # posted 写：下一次访问可以紧跟着来

    def _r(self, idx):
        rd = self.m.step(read=1, addr=idx)
        self.m.idle(READ_WAIT + self.gap)  # 主机等应答（T+8）之后才发下一次访问
        assert rd.value is not None, rd
        return rd

    # ---------------------------------------------------------------- 期望
    def mtip_known(self, cmp=None):
        if cmp is None:
            cmp = self.m.mtimecmp
        if self.mt_lo is None:
            return 0 if cmp == MASK64 else None
        if cmp <= self.mt_lo:
            return 1
        if cmp > self.mt_lo + SPAN:
            return 0
        return None

    def _expect(self, idx, rd, how):
        v = rd.value
        if how == "status":
            k = self.mtip_known()
            assert k is not None, "生成器自检：读 IRQ_STATUS 时 MTIP 不能确定"
            assert ((v >> 7) & 1) == k, f"生成器自检：模型 MTIP={(v >> 7) & 1}，按区间应为 {k}"
            return [idx, hx(v)]
        if how == "mtimehi":
            lo, hi = self.mt_lo >> 32, (self.mt_lo + SPAN) >> 32
            assert rd.kind == "clint" and rd.size == 4 and rd.addr == A_MTIME_HI, rd
            assert v == lo, f"生成器自检：mtime 高半字读到 {v:#x}，应恰为 W>>32={lo:#x}（原始值各遍相同）"
            return [idx, hx(lo), [{"mask": hx(MASK64), "ranges": [[hx(lo), hx(hi)]]}]]
        assert how == "exact"
        if idx == IDX_BUS_DATA and rd.kind == "clint":
            off = rd.addr - CLINT_BASE
            assert off not in (0xBFF8, 0xBFFC) and not (rd.size == 8 and off == 0xBFF4), \
                "生成器自检：mtime 的读必须写成范围"
        return [idx, hx(v)]

    def group(self, name, writes, reads):
        """writes: [(idx, value)]；reads: [(idx, how)]。按板子的顺序在模型上执行并记录期望。
        组内 BUS_DATA 写之后若还有写，插入 PAD_WRITES 次 ID 写；读的前面加上两个间隔读（§11）。"""
        padded = []
        for k, (i, v) in enumerate(writes):
            padded.append((i, v))
            if i == IDX_BUS_DATA and k + 1 < len(writes):
                padded += [(IDX_ID, 0)] * PAD_WRITES
        writes = padded
        assert all(i not in (IDX_ID, IDX_UNDEF) for i, _ in reads), f"生成器自检：{name} 自己读了间隔读的索引"
        reads = SPACER_READS + list(reads)
        idxs = [i for i, _ in reads]
        assert len(set(idxs)) == len(idxs), f"生成器自检：组内索引重复读 {idxs}"
        assert IDX_BUS_COUNT not in idxs
        assert idxs.count(IDX_BUS_DATA) <= 1
        n_bd = sum(1 for i, _ in writes if i == IDX_BUS_DATA) + idxs.count(IDX_BUS_DATA)
        assert n_bd >= 1, "生成器自检：每组至少一次 BUS_DATA 访问"
        for i, _ in writes + [(r, 0) for r in idxs]:
            assert i not in SHELL_IDX
        c0 = self._r(IDX_BUS_COUNT).value                 # deltas：写之前
        for i, v in writes:
            kind, off = classify(self.m.bus_addr, self.m.bus_size)
            if i == IDX_BUS_DATA and kind == "clint" and off in (0xBFF8, 0xBFFC):
                assert self.m.bus_size == 8 and off == 0xBFF8, "生成器自检：板上只对 mtime 做 64 位整写"
                self.mt_lo = v & MASK64
                assert self.mt_lo <= W_MAX
                assert (self.mt_lo & MASK32) <= LO_MAX, "生成器自检：写 mtime 的低 32 位须 ≤ 2^31"
            self._w(i, v)
            if i == IDX_BUS_DATA:
                k = self.mtip_known()
                assert k is not None, f"生成器自检：{name} 组的写之后 MTIP 不能确定（mtimecmp={self.m.mtimecmp:#x}）"
                # 模型的 MTIP 在 T+4 才跟上（A-11），与区间结论的比较在读 IRQ_STATUS 时做（_expect）
        exp = []
        for i, how in reads:
            exp.append(self._expect(i, self._r(i), how))
        c1 = self._r(IDX_BUS_COUNT).value                 # deltas：读之后
        assert (c1 - c0) & MASK64 == n_bd, (name, c0, c1, n_bd)
        for i in STATUS.values():                         # status：组后读，不比较
            if i not in idxs and i != IDX_BUS_COUNT:
                self._r(i)
        gid = f"g{len(self.groups) + 1:05d}_{name}"
        self.groups.append({"id": gid, "writes": [[i, hx(v & MASK64)] for i, v in writes], "reads": exp,
                            "deltas": [[IDX_BUS_COUNT, n_bd]]})
        self.stats[name] = self.stats.get(name, 0) + 1

    # ---------------------------------------------------------------- 组的种类
    def addr_w(self, addr, size):
        return [(IDX_BUS_ADDR, addr), (IDX_BUS_SIZE, size)]

    @staticmethod
    def lo_fix(W):
        """把 W 的低 32 位压到 ≤ 2^31（必要时减 2^31）。"""
        if (W & MASK32) > LO_MAX:
            W -= 1 << 31
        return W

    def mtime_write_back(self, W):
        """64 位整写 mtime，再用 4 字节读高半字读回（按范围比较）。"""
        return (self.addr_w(A_MTIME, 8) + [(IDX_BUS_DATA, W)] + [(IDX_BUS_ADDR, A_MTIME_HI), (IDX_BUS_SIZE, 4)])

    def g_start(self):
        W = self.lo_fix(self.rng.randrange(1 << 20, 1 << 48))
        self.group("start", self.mtime_write_back(W),
                   [(IDX_BUS_DATA, "mtimehi"), (IDX_IRQ_STATUS, "status"), (IDX_IRQ_LINES, "exact")])

    def g_lines(self):
        r = self.rng
        cur = self.m.irq_lines
        x = r.random()
        if x < 0.5:
            v = cur ^ (1 << r.randrange(1, NSRC + 1))
        elif x < 0.7:
            v = cur | (1 << r.randrange(1, NSRC + 1))
        elif x < 0.85:
            v = r.getrandbits(64)
        else:
            v = r.choice((0, SRC_MASK, MASK64, cur & ~(1 << r.randrange(1, NSRC + 1))))
        self.group("lines", [(IDX_IRQ_LINES, v)] + self.addr_w(A_PENDING, 4),
                   [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status"), (IDX_IRQ_LINES, "exact")])

    def g_claim(self):
        self.group("claim", self.addr_w(A_CLAIM, 4), [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])

    def g_complete(self):
        r = self.rng
        ins = [i for i in range(1, NSRC + 1) if (self.m.insvc >> i) & 1]
        if ins and r.random() < 0.75:
            cid = r.choice(ins)
        else:
            cid = r.choice((0, 17, MASK32, r.randrange(1, NSRC + 1), r.randrange(1, NSRC + 1), 0x1_0000 | r.randrange(1, 17),
                            0x8000_0000 | r.randrange(1, 17)))
        self.group("complete", self.addr_w(A_CLAIM, 4) + [(IDX_BUS_DATA, cid), (IDX_BUS_ADDR, A_PENDING)],
                   [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])

    def plic_write(self):
        r = self.rng
        x = r.random()
        if x < 0.6:
            a = a_prio(r.randrange(0, NSRC + 1))
            v = r.randrange(0, 8) if r.random() < 0.8 else r.getrandbits(32)
        elif x < 0.8:
            v = r.getrandbits(32) | (SRC_MASK if r.random() < 0.5 else 0)
            a = A_ENABLE
        else:
            a = A_THRESHOLD
            v = r.choice((0, 0, 0, 1, 1, 2, 3, 4, 7, r.getrandbits(32)))
        return a, v

    def g_plic_wr(self):
        a, v = self.plic_write()
        self.group("plic_wr", self.addr_w(a, 4) + [(IDX_BUS_DATA, v)],
                   [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])

    def g_plic_rd(self):
        r = self.rng
        a = r.choice([A_PENDING, A_PENDING, A_ENABLE, A_THRESHOLD, a_prio(0)] + [a_prio(i) for i in range(1, 17)] +
                     [PLIC_BASE + o for o in (0x44, 0xFFC, 0x1004, 0x2004, 0x2080, 0x20_0008, 0x20_1000, 0x20_1004,
                                              0x3FF_FFFC)])
        self.group("plic_rd", self.addr_w(a, 4), [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])

    def g_msip(self):
        r = self.rng
        size = r.choice((4, 4, 4, 8))
        v = r.getrandbits(64)
        self.group("msip", self.addr_w(A_MSIP, size) + [(IDX_BUS_DATA, v)],
                   [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])

    def cmp_value(self):
        """只返回能确定 MTIP 的 mtimecmp：≤ W（MTIP 1）或 > W + 2^40（MTIP 0），含两侧的边界值。"""
        r = self.rng
        lo = self.mt_lo
        x = r.random()
        if x < 0.45:
            v = r.randrange(0, lo + 1) if r.random() < 0.5 else max(0, lo - r.randrange(0, 1 << 20))
        elif x < 0.9:
            v = min(MASK64, lo + SPAN + 1 + (r.randrange(0, 1 << 20) if r.random() < 0.5 else r.getrandbits(60)))
        elif x < 0.95:
            v = MASK64
        else:
            v = r.choice((lo, lo + SPAN + 1, 0))           # 边界：恰等于 W、恰超出范围一拍、0
        assert self.mtip_known(v) is not None
        return v

    def g_mtimecmp(self):
        r = self.rng
        x = r.random()
        cmp = self.m.mtimecmp
        rd = [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")]
        if x >= 0.6:
            # 半写：新的 mtimecmp 也要能确定 MTIP；挑 20 次都不行就退回 64 位整写
            for _ in range(20):
                v = self.cmp_value()
                if x < 0.8:
                    new = ((v >> 32) << 32) | (cmp & MASK32)
                    if self.mtip_known(new) is not None:
                        self.group("mtimecmp_hi", self.addr_w(A_MTIMECMP_HI, 4) + [(IDX_BUS_DATA, v >> 32)], rd)
                        return
                else:
                    new = (cmp & ~MASK32 & MASK64) | (v & MASK32)
                    if self.mtip_known(new) is not None:
                        self.group("mtimecmp_lo",
                                   self.addr_w(A_MTIMECMP, 4) + [(IDX_BUS_DATA, (v & MASK32) | (r.getrandbits(32) << 32))],
                                   rd)
                        return
            self.half_fallback += 1
        v = self.cmp_value()
        self.group("mtimecmp", self.addr_w(A_MTIMECMP, 8) + [(IDX_BUS_DATA, v)], rd)

    def g_mtime_wr(self):
        r = self.rng
        cmp = self.m.mtimecmp
        for _ in range(200):
            x = r.random()
            if x < 0.35 and cmp <= W_MAX:
                W = r.randrange(cmp, min(W_MAX, cmp + (1 << 33)) + 1)                 # mtime ≥ cmp：MTIP 1
            elif x < 0.7 and cmp > SPAN + 1:
                W = max(0, cmp - SPAN - 1 - r.randrange(0, 1 << 33))                # mtime + 2^40 < cmp：MTIP 0
            else:
                W = r.randrange(0, W_MAX + 1)
            W = self.lo_fix(W)
            if 0 <= W <= W_MAX and (W >= cmp or W + SPAN < cmp):
                break
        else:
            raise AssertionError(f"生成器自检：找不到让 MTIP 确定的 mtime（mtimecmp={cmp:#x}）")
        self.group("mtime_wr", self.mtime_write_back(W), [(IDX_BUS_DATA, "mtimehi"), (IDX_IRQ_STATUS, "status")])

    def g_mtime_rd(self):
        self.group("mtime_rd", self.addr_w(A_MTIME_HI, 4), [(IDX_BUS_DATA, "mtimehi"), (IDX_IRQ_STATUS, "status")])

    def g_clint_rd(self):
        r = self.rng
        a, s = r.choice(((A_MSIP, 4), (A_MSIP, 8), (A_MTIMECMP, 8), (A_MTIMECMP, 4), (A_MTIMECMP_HI, 4),
                         (CLINT_BASE + 0x4008, 8), (CLINT_BASE + 0xBFF0, 8), (CLINT_BASE + 0x8000, 4),
                         (CLINT_BASE + 0x0004, 4), (CLINT_BASE + 0xFFFC, 4)))
        self.group("clint_rd", self.addr_w(a, s), [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])

    def illegal_target(self):
        r = self.rng
        x = r.random()
        if x < 0.3:     # 非法宽度，地址是真寄存器
            return (r.choice((A_MSIP, A_MTIMECMP, A_PENDING, A_ENABLE, A_THRESHOLD, A_CLAIM, a_prio(3))),
                    r.choice((0, 1, 2, 3, 5, 6, 7, 9, 12, 15)), None)
        if x < 0.5:     # 未对齐
            a, s, back = r.choice(((A_MSIP + 2, 4, A_MSIP), (A_MTIME_HI, 8, None), (A_MTIMECMP + 4, 8, A_MTIMECMP),
                                   (A_MTIMECMP + 1, 4, A_MTIMECMP), (A_ENABLE + 2, 4, A_ENABLE),
                                   (A_CLAIM + 1, 4, None), (a_prio(5) + 3, 4, a_prio(5))))
            return a, s, back
        if x < 0.7:     # PLIC 的 8 字节访问
            a, back = r.choice(((A_THRESHOLD, A_THRESHOLD), (A_PENDING, A_PENDING), (A_ENABLE, A_ENABLE),
                                (a_prio(2), a_prio(2)), (PLIC_BASE, a_prio(1))))
            return a, 8, back
        # 两个窗口之外（含寄存器的别名）
        a = r.choice((0, 0x01FF_FFFC, 0x0201_0000, 0x0201_0000 + 0x4000, 0x0BFF_FFFC, 0x1000_0000, 0x1020_0004,
                      0x0800_2000, 0xFFFF_FFF8, (r.getrandbits(28) << 4) | 0x8000_0000))
        return a, r.choice((4, 8)), None

    def g_illegal(self):
        r = self.rng
        a, s, back = self.illegal_target()
        assert classify(a, s)[0] == "illegal", (hex(a), s)
        if r.random() < 0.5:
            self.group("illegal_rd", self.addr_w(a, s), [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])
        else:
            if back is None:
                back = r.choice((A_MSIP, A_ENABLE, A_THRESHOLD, A_MTIMECMP_HI))
            v = r.getrandbits(64)
            self.group("illegal_wr", self.addr_w(a, s) + [(IDX_BUS_DATA, v)] + self.addr_w(back, 4),
                       [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])

    def g_soft(self):
        r = self.rng
        while True:
            a = r.getrandbits(32)
            s = r.randrange(0, 16)
            if classify(a, s)[0] == "illegal" and not (CLINT_BASE <= a < CLINT_BASE + 0x10000):
                break
        undef = r.randrange(8, 1 << 18)
        while undef in SHELL_IDX:
            undef = r.randrange(8, 1 << 18)
        writes = [(r.choice((IDX_ID, IDX_IRQ_STATUS, IDX_BUS_COUNT, undef)), r.getrandbits(64)),
                  (IDX_BUS_ADDR, a | (r.getrandbits(32) << 32)), (IDX_BUS_SIZE, s | (r.getrandbits(60) << 4)),
                  (IDX_BUS_DATA, r.getrandbits(64))]
        self.group("soft", writes, [(IDX_BUS_ADDR, "exact"), (IDX_BUS_SIZE, "exact"),
                                    (undef, "exact"), (IDX_IRQ_LINES, "exact"), (IDX_IRQ_STATUS, "status")])

    def g_multi(self):
        """2..4 次写（PLIC/msip/mtimecmp/线），最后读一个寄存器。"""
        r = self.rng
        writes = []
        for _ in range(r.randrange(2, 5)):
            x = r.random()
            if x < 0.5:
                a, v = self.plic_write()
                writes += self.addr_w(a, 4) + [(IDX_BUS_DATA, v)]
            elif x < 0.65:
                writes += self.addr_w(A_MSIP, 4) + [(IDX_BUS_DATA, r.getrandbits(32))]
            elif x < 0.8:
                writes += self.addr_w(A_MTIMECMP, 8) + [(IDX_BUS_DATA, self.cmp_value())]
            else:
                writes += [(IDX_IRQ_LINES, self.m.irq_lines ^ (1 << r.randrange(1, 17)) if not writes else
                            r.getrandbits(17))]
        a = r.choice((A_PENDING, A_ENABLE, A_THRESHOLD, A_CLAIM, a_prio(r.randrange(1, 17)), A_MSIP))
        self.group("multi", writes + self.addr_w(a, 4), [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])

    def g_drain(self):
        """把 PLIC/CLINT 恢复到复位状态（每遍最后几组）。"""
        w = [(IDX_IRQ_LINES, 0), (IDX_BUS_SIZE, 4), (IDX_BUS_ADDR, A_ENABLE), (IDX_BUS_DATA, SRC_MASK)]
        for i in range(1, NSRC + 1):
            w += [(IDX_BUS_ADDR, a_prio(i)), (IDX_BUS_DATA, 1)]
        w += [(IDX_BUS_ADDR, A_THRESHOLD), (IDX_BUS_DATA, 0), (IDX_BUS_ADDR, A_PENDING)]
        self.group("drain_setup", w, [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])
        for _ in range(NSRC + 1):
            self.group("drain_claim", self.addr_w(A_CLAIM, 4), [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status")])
            if self.groups[-1]["reads"][len(SPACER_READS)][1] == "0x0":
                break
        else:
            raise AssertionError("生成器自检：claim 17 次仍未得到 0")
        w = self.addr_w(A_CLAIM, 4) + [(IDX_BUS_DATA, i) for i in range(1, NSRC + 1)]
        w += [(IDX_BUS_ADDR, A_ENABLE), (IDX_BUS_DATA, 0)]
        for i in range(1, NSRC + 1):
            w += [(IDX_BUS_ADDR, a_prio(i)), (IDX_BUS_DATA, 0)]
        w += [(IDX_BUS_ADDR, A_THRESHOLD), (IDX_BUS_DATA, 0), (IDX_BUS_ADDR, A_MSIP), (IDX_BUS_DATA, 0),
              (IDX_BUS_ADDR, A_MTIMECMP), (IDX_BUS_SIZE, 8), (IDX_BUS_DATA, MASK64),
              (IDX_BUS_ADDR, A_PENDING), (IDX_BUS_SIZE, 4)]
        self.group("drain_end", w, [(IDX_BUS_DATA, "exact"), (IDX_IRQ_STATUS, "status"), (IDX_IRQ_LINES, "exact")])

    # ---------------------------------------------------------------- 一遍
    def state(self):
        m = self.m
        return (m.mtimecmp, m.msip, tuple(m.prio), m.en, m.thr, m.pend, m.insvc, m.irq_lines, m.lvl)

    def build(self):
        r = self.rng
        reset_state = self.state()
        kinds = [(self.g_lines, 14), (self.g_claim, 12), (self.g_complete, 10), (self.g_plic_wr, 13),
                 (self.g_plic_rd, 7), (self.g_msip, 5), (self.g_mtimecmp, 8), (self.g_mtime_wr, 3),
                 (self.g_mtime_rd, 5), (self.g_clint_rd, 4), (self.g_illegal, 8), (self.g_soft, 4),
                 (self.g_multi, 7)]
        fns = [f for f, _ in kinds]
        wts = [w for _, w in kinds]
        self.g_start()
        n_drain = 2 + NSRC + 2           # drain 的组数上界
        while len(self.groups) < N_GROUPS - n_drain:
            r.choices(fns, wts)[0]()
        self.g_drain()
        while len(self.groups) < N_GROUPS:     # 补足：只读、不改状态的组
            self.g_plic_rd()
        end = self.state()
        assert end == reset_state, f"生成器自检：一遍结束的状态 {end} 不等于开始时的 {reset_state}"
        return {"runs": RUNS, "groups": self.groups, "status": STATUS}


def dump(doc):
    lines = ['{"runs": %d,' % doc["runs"], ' "status": %s,' % json.dumps(doc["status"]), ' "groups": [']
    gs = doc["groups"]
    for k, g in enumerate(gs):
        lines.append("  " + json.dumps(g, separators=(",", ":")) + ("," if k + 1 < len(gs) else ""))
    lines.append(" ]}")
    return "\n".join(lines) + "\n"


def generate(gap, wgap=None):
    g = Gen(gap, wgap)
    doc = g.build()
    return dump(doc), g


def replay_check(doc, gap, wgap, run_gap=1_000_000):
    """在新的模型上按板子的顺序把文件连跑 doc["runs"] 遍：每个比较的读，原始值必须等于期望字（各遍相同），
    MTIP 不掩，delta 相符。读之后等应答再空 gap 拍，写之后空 wgap 拍（0：posted 写紧跟下一次访问）。返回比较的读数。"""
    m = IrqCtrlModel()
    m.step(rst_n=0)
    m.idle(5000)

    def acc(write, idx, v=0):
        if write:
            rd = m.step(write=1, addr=idx, wdata=v)
            m.idle(wgap)
        else:
            rd = m.step(read=1, addr=idx)
            m.idle(READ_WAIT + gap)
        return rd

    n = 0
    for run in range(doc["runs"]):
        for g in doc["groups"]:
            gid = g["id"]
            c0 = acc(0, IDX_BUS_COUNT).value
            for i, v in g["writes"]:
                acc(1, i, int(v, 16))
            for rdspec in g["reads"]:
                i, want = rdspec[0], int(rdspec[1], 16)
                assert len(rdspec) == 2 or isinstance(rdspec[2], list), f"{gid}: 不应有掩码读 {rdspec}"
                got = acc(0, i).value
                assert got == want, f"自检（gap {gap}，第 {run + 1} 遍）{gid} 索引 {i}：原始值 {got:#x} ≠ 期望字 {want:#x}"
                if len(rdspec) == 3:
                    for f in rdspec[2]:
                        mask = int(f["mask"], 16)
                        sh = (mask & -mask).bit_length() - 1
                        fv = (got & mask) >> sh
                        assert any(int(a, 16) <= fv <= int(b, 16) for a, b in f["ranges"]), (gid, hex(got))
                n += 1
            c1 = acc(0, IDX_BUS_COUNT).value
            for i, d in g["deltas"]:
                assert i == IDX_BUS_COUNT and (c1 - c0) & MASK64 == d, f"{gid}: delta {(c1 - c0) & MASK64} ≠ {d}"
            for i in STATUS.values():
                acc(0, i)
        m.idle(run_gap)                     # 两遍之间主机的停顿
    return n


def main():
    args = sys.argv[1:]
    check = False
    if args and args[0] == "--check":
        check = True
        args = args[1:]
    out = args[0] if args else "tests/board_vectors.json"
    text, g = generate(*PACINGS[0])
    for p in PACINGS[1:]:
        assert generate(*p)[0] == text, f"生成器自检：期望值随访问节奏变化（{PACINGS[0]} 与 {p} 不同）"
    doc = json.loads(text)
    ncmp = [replay_check(doc, *p) for p in PACINGS]     # 不许掩码读、原始值 == 期望字、delta 相符
    nacc = sum(1 + len(gr["writes"]) + len(gr["reads"]) + 1 for gr in g.groups)
    info = (f"groups={len(g.groups)} runs={RUNS} half_fallback={g.half_fallback} accesses_per_run≈{nacc} "
            f"replay_compared={ncmp} kinds={dict(sorted(g.stats.items()))}")
    if check:
        old = open(out).read()
        assert old == text, f"{out} 与生成器的输出不同"
        print("same", info)
    else:
        with open(out, "w") as f:
            f.write(text)
        print("wrote", out, info)


if __name__ == "__main__":
    main()
