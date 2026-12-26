"""生成 tests/board_vectors.json（spec/architecture.md 第 8 节；notes/test-plan.md 的 BOARD 部分）。

  python3 tests/gen_board_vectors.py [输出路径]

- 2,000 个随机序列，组 id 为 sNNNN_gK；每个序列 3 或 4 组；runs=3。
- 每组：写（固定次序：关看门狗/停定时器 → 清标志/清复位次数 → 配置 → 启动/使能 → 喂狗）、
  1..3 个延时读（组内索引互不相同，期望 0x3E8）、然后读回。
- 期限只用两类：“短”（≤ 900 拍，一次延时读保证的 1001 拍一定已过）和“长”（≥ 2^31 拍，按每个序列
  < 1e9 拍的上限一定没到）。于是所有标志位、复位次数（没有真正超时时）和配置都精确比较；一直在走的
  计数值和真正超时之后的复位次数按范围检查：
    单调的（长定时器的 TMR_COUNT、长 T 的 WDT_COUNT、短 T 之后的 WDT_RESETS）：
      下限 = 最小节奏（每次访问隔 1 拍、延时读后隔 W+1 拍、不算 status 读）下模型的值，
      上限 = 1e9 拍能走到的值；
    回绕的（短周期自动重装的 TMR_COUNT、短 T 的 WDT_COUNT）：[0, CMP1] / [0, max(T,1)-1]。
- 生成后用 5 种主机节奏（最小、间隔 16、约 440±、随机重尾、把每个序列拉到接近 1e9 拍）把整个文件
  按 3 遍重放：精确的读在每种节奏下都必须相等，范围读都必须在范围内；否则生成失败。
- 每组至少有一个精确比较的读，期望值不是 0、不是全 1、也不等于该索引上一次被读到的值（含 status 读、
  上一遍的末尾）：在什么都不做的板子上会失败。
"""

import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wdt_ref as R  # noqa: E402

SEED = 0x7DFE38
N_SEQ = 2000
RUNS = 3
UPPER = 10 ** 9            # 一个序列从第一次访问到最后一次读 < 1e9 拍（spec 第 8 节）
SHORT = 900                # 短期限上限（拍）
LONG = 1 << 31             # 长期限下限（拍）
STATUS = {"TMR_CTRL": R.TMR_CTRL, "TMR_FLAGS": R.TMR_FLAGS, "WDT_CTRL": R.WDT_CTRL,
          "WDT_FLAGS": R.WDT_FLAGS, "WDT_RESETS": R.WDT_RESETS}
STATUS_IDX = list(STATUS.values())
ALL64 = R.M64


def ceil_div(a, b):
    return -(-a // b)


# ---------------------------------------------------------------------------
# 序列的符号状态：决定哪些操作合法、每个读按精确还是按范围比较
# ---------------------------------------------------------------------------
class Track:
    def __init__(self):
        # 定时器
        self.tkind = "stopped"     # stopped | SO | SA | L
        self.tcount = "unknown"    # exact | mono | wrap | unknown
        self.psc = 0
        self.c0 = 0
        self.c1 = R.M32
        self.mode = 0
        self.t_hi = None
        # 看门狗
        self.en = False
        self.wcls = None           # S | L
        self.T = R.M32
        self.wcount = "unknown"    # mono | wrap | unknown
        self.resets = "exact"      # exact | ranged
        self.tpmin = None
        self.wT_frozen = None      # 关闭时冻结计数所在的 T（wrap 范围用）


def pick_timer(rng, kind):
    """返回 (psc, c0, c1, mode)。"""
    if kind in ("SO", "SA"):
        psc = rng.choice([0, 0, 0, rng.randrange(1, 10), rng.randrange(1, 10),
                          rng.randrange(10, 100)])
        if kind == "SO":
            c1max = SHORT // (psc + 1)
            c1 = rng.choice([0, 1, rng.randrange(0, c1max + 1), rng.randrange(0, c1max + 1), c1max])
            mode = 1
        else:
            c1max = SHORT // (psc + 1) - 1
            c1 = rng.choice([0, 1, rng.randrange(0, c1max + 1), rng.randrange(0, c1max + 1), c1max])
            mode = 0
        if rng.random() < 0.7:
            c0 = rng.choice([0, c1, rng.randrange(0, c1 + 1), rng.randrange(0, c1 + 1)])
        else:
            c0 = rng.choice([c1 + 1, rng.randrange(c1 + 1, 1 << 32), rng.randrange(c1 + 1, c1 + 50)])
        return psc, c0 & R.M32, c1, mode
    # L：长定时器
    psc = rng.choice([0, 0, rng.randrange(0, 16), rng.randrange(0, 1000), rng.randrange(0, 1 << 16),
                      0xFFFF])
    lo1 = ceil_div(LONG, psc + 1)
    c1 = rng.choice([R.M32, rng.randrange(lo1, 1 << 32), lo1])
    if rng.random() < 0.5:
        c0 = rng.choice([0, SHORT // (psc + 1), rng.randrange(0, SHORT // (psc + 1) + 1)])
    else:
        c0 = rng.choice([rng.randrange(lo1, 1 << 32), R.M32, lo1])
    return psc, c0, c1, rng.randrange(2)


def pick_T(rng, cls):
    if cls == "S":
        return rng.choice([0, 1, 2, rng.randrange(0, 50), rng.randrange(0, SHORT + 1), SHORT])
    return rng.choice([LONG, R.M32, rng.randrange(LONG, 1 << 32), rng.randrange(LONG, 1 << 32)])


# ---------------------------------------------------------------------------
# 计划一组的写
# ---------------------------------------------------------------------------
def plan_group(rng, tr, pos):
    """pos: first | mid | last。返回 (writes, changed_regs)，并更新 tr。"""
    w = []
    changed = []
    # --- 决定动作 ---
    dis_w = stop_t = False
    clr_t = clr_w = clr_r = None
    tcfg = None            # 新的定时器配置 (psc, c0, c1, mode)，随后启动
    tstart = False
    cmp0_new = None
    toggle = False
    wT = None
    enable = False
    feeds = []
    if pos == "first":
        dis_w = stop_t = True
        clr_t, clr_w, clr_r = 3, 7, rng.randrange(1 << 64)
        if rng.random() < 0.88:
            tcfg = pick_timer(rng, rng.choice(["SO", "SA", "L", "L"]))
            tstart = True
        else:
            tcfg = pick_timer(rng, rng.choice(["SO", "SA", "L"]))
        if rng.random() < 0.88:
            cls = "S" if rng.random() < 0.35 else "L"
            wT = (pick_T(rng, cls), cls)
            enable = True
        else:
            wT = (pick_T(rng, rng.choice("SL")), None)
    elif pos == "last":
        dis_w = stop_t = True
        if rng.random() < 0.4:
            clr_t = rng.randrange(4)
        if rng.random() < 0.4:
            clr_w = rng.randrange(8)
        if rng.random() < 0.3:
            clr_r = rng.randrange(1 << 64)
    else:
        running = tr.tkind in ("SA", "L")
        r = rng.random()
        if tr.tkind == "stopped" or tr.tkind == "SO":
            if r < 0.5:
                stop_t = True
                tcfg = pick_timer(rng, rng.choice(["SO", "SA", "L"]))
                tstart = True
        else:
            if r < 0.2:
                stop_t = True
            elif r < 0.45:
                stop_t = True
                tcfg = pick_timer(rng, rng.choice(["SO", "SA", "L"]))
                tstart = True
            elif r < 0.6 and tr.tkind == "L":
                toggle = True
            elif r < 0.75:
                if tr.tkind == "L":
                    lo1 = max(ceil_div(LONG, tr.psc + 1), UPPER // (tr.psc + 1) + 1)
                    cmp0_new = rng.randrange(lo1, 1 << 32)
                elif tr.c1 >= 1:
                    cmp0_new = rng.randrange(0, tr.c1 + 1)
        if rng.random() < 0.3:
            clr_t = rng.choice([1, 2, 3, rng.randrange(1 << 64)])
        r = rng.random()
        if tr.en:
            if r < 0.15:
                dis_w = True
            elif r < 0.3:
                dis_w = True
                cls = "S" if rng.random() < 0.35 else "L"
                wT = (pick_T(rng, cls), cls)
                enable = True
            elif r < 0.4 and tr.wcls == "L":
                wT = (pick_T(rng, "L"), "keep")
        else:
            if r < 0.45:
                cls = "S" if rng.random() < 0.35 else "L"
                wT = (pick_T(rng, cls), cls)
                enable = True
        if rng.random() < 0.3:
            clr_w = rng.choice([1, 2, 4, 7, rng.randrange(8), rng.randrange(1 << 64)])
        ws_enabled_at_clear = tr.en and tr.wcls == "S" and not dis_w
        if rng.random() < 0.2 and not ws_enabled_at_clear:
            clr_r = rng.randrange(1 << 64)
        for _ in range(rng.choice([0, 0, 1, 1, 1, 2])):
            feeds.append(R.MAGIC if rng.random() < 0.55 else bad_value(rng))

    # --- 写，固定次序 ---
    if dis_w:
        w.append((R.WDT_CTRL, rng.choice([0, 2, 0xFFFF_FFFF_0000_0000])))
        tr.en = False
    if stop_t:
        mode = rng.randrange(2)
        w.append((R.TMR_CTRL, mode << 1))
        if tr.tkind == "SO":
            tr.tcount = "exact"
        elif tr.tkind == "SA":
            tr.tcount = "wrap"
        elif tr.tkind == "L":
            tr.tcount = "mono"
        if pos == "first":
            tr.tcount = "unknown"
        tr.tkind = "stopped"
        tr.mode = mode
        changed.append(R.TMR_CTRL)
    if clr_t is not None:
        w.append((R.TMR_FLAGS, clr_t))
    if clr_w is not None:
        w.append((R.WDT_FLAGS, clr_w))
    if clr_r is not None:
        w.append((R.WDT_RESETS, clr_r))
        tr.resets = "exact"
        tr.tpmin = None
    if pos == "first":
        tr.wcount = "unknown"
    if tcfg is not None:
        psc, c0, c1, mode = tcfg
        hi = lambda: rng.randrange(1 << 32) << 32 if rng.random() < 0.2 else 0
        w.append((R.TMR_PSC, psc | (rng.randrange(1, 1 << 16) << 16 if rng.random() < 0.2 else 0)))
        w.append((R.TMR_CMP0, c0 | hi()))
        w.append((R.TMR_CMP1, c1 | hi()))
        tr.psc, tr.c0, tr.c1 = psc, c0, c1
        changed += [R.TMR_PSC, R.TMR_CMP0, R.TMR_CMP1]
    if cmp0_new is not None:
        w.append((R.TMR_CMP0, cmp0_new))
        tr.c0 = cmp0_new
        changed.append(R.TMR_CMP0)
    if wT is not None:
        T, cls = wT
        w.append((R.WDT_TIMEOUT, T | (rng.randrange(1 << 32) << 32 if rng.random() < 0.2 else 0)))
        tr.T = T
        changed.append(R.WDT_TIMEOUT)
    if tstart:
        psc, c0, c1, mode = tcfg
        w.append((R.TMR_CTRL, 1 | (mode << 1) | (rng.randrange(1 << 30) << 2
                                                if rng.random() < 0.1 else 0)))
        kind = "SO" if mode == 1 and c1 * (psc + 1) <= SHORT else \
               "SA" if mode == 0 and (c1 + 1) * (psc + 1) <= SHORT else "L"
        tr.tkind = kind
        tr.mode = mode
        tr.tcount = {"SO": "exact", "SA": "wrap", "L": "mono"}[kind]
        tr.t_hi = c1 if kind == "SA" else UPPER // (psc + 1)   # 范围按启动时的配置定
        if kind == "SO":
            tr.tkind = "SO"          # 读之前一定已经停住
        changed.append(R.TMR_CTRL)
    if toggle:
        tr.mode ^= 1
        w.append((R.TMR_CTRL, 1 | (tr.mode << 1)))
        changed.append(R.TMR_CTRL)
    if enable:
        T, cls = wT
        w.append((R.WDT_CTRL, 1))
        tr.en = True
        tr.wcls = cls
        tr.wcount = "mono" if cls == "L" else "wrap"
        tr.wT_frozen = T
        if cls == "S":
            tr.resets = "ranged"
            tp = max(T, 1)
            tr.tpmin = tp if tr.tpmin is None else min(tr.tpmin, tp)
        changed.append(R.WDT_CTRL)
    elif wT is not None and wT[1] == "keep":
        pass
    for v in feeds:
        w.append((R.WDT_FEED, v))
        if tr.en:
            changed += [R.WDT_FLAGS, R.WDT_RESETS, R.WDT_COUNT]
    return w, changed


def bad_value(rng):
    k = rng.randrange(5)
    if k == 0:
        return R.MAGIC ^ (1 << rng.randrange(64))
    if k == 1:
        return R.MAGIC | (rng.randrange(1, 1 << 32) << 32)
    if k == 2:
        return rng.choice([0, R.M64, R.MAGIC + 1, R.MAGIC - 1, R.MAGIC << 32])
    v = rng.randrange(1 << 64)
    return v if v != R.MAGIC else 1


def marker_write(rng, tr):
    """一个不影响确定性的配置写，返回 (addr, value) 或 None。"""
    opts = []
    if tr.tkind == "stopped":          # 本组之后仍停着（本组启动的 SO 不算）
        opts += [R.TMR_PSC, R.TMR_CMP0, R.TMR_CMP1]
    if not tr.en:
        opts.append(R.WDT_TIMEOUT)
    if tr.en and tr.wcls == "L":
        opts.append("TL")
    if tr.tkind == "L":
        opts.append("C0L")
    if tr.tkind == "SA" and tr.c1 >= 1:
        opts.append("C0S")
    if not opts:
        return None
    o = rng.choice(opts)
    if o == R.TMR_PSC:
        v = rng.randrange(1 << 16)
        tr.psc = v
        return (R.TMR_PSC, v)
    if o == R.TMR_CMP0:
        v = rng.randrange(1 << 32)
        tr.c0 = v
        return (R.TMR_CMP0, v)
    if o == R.TMR_CMP1:
        v = rng.randrange(1 << 32)
        tr.c1 = v
        return (R.TMR_CMP1, v)
    if o == R.WDT_TIMEOUT:
        v = rng.randrange(1 << 32)
        tr.T = v
        return (R.WDT_TIMEOUT, v)
    if o == "TL":
        v = pick_T(rng, "L")
        tr.T = v
        return (R.WDT_TIMEOUT, v)
    if o == "C0L":
        lo1 = max(ceil_div(LONG, tr.psc + 1), UPPER // (tr.psc + 1) + 1)
        v = rng.randrange(lo1, 1 << 32)
        tr.c0 = v
        return (R.TMR_CMP0, v)
    v = rng.randrange(0, tr.c1 + 1)
    tr.c0 = v
    return (R.TMR_CMP0, v)


def classify(tr, addr):
    """读的比较方式：('exact',) | ('mono', hi) | ('wrap', hi) | ('ranged', extra) | None（不读）。"""
    if addr == R.TMR_COUNT:
        if tr.tcount == "unknown":
            return None
        if tr.tcount == "exact":
            return ("exact",)
        if tr.tcount == "wrap":
            return ("wrap", tr.t_hi)
        return ("mono", tr.t_hi)
    if addr == R.WDT_COUNT:
        if tr.wcount == "unknown":
            return None
        if tr.wcount == "wrap":
            return ("wrap", max(tr.wT_frozen, 1) - 1)
        return ("mono", UPPER)
    if addr == R.WDT_RESETS:
        if tr.resets == "exact":
            return ("exact",)
        return ("ranged", UPPER // tr.tpmin)
    return ("exact",)


# ---------------------------------------------------------------------------
# 应用向量：一种主机节奏下的 3 遍
# ---------------------------------------------------------------------------
def run_file(groups, seq_of, pacing, rng, runs=RUNS, status=True):
    """返回 vals[run][gi] = 该组 reads 的值列表，以及每遍的访问数。"""
    m = R.Model()
    m.edge(rst_n=0)
    out = []
    accesses = []
    prev_delay = [False]

    def acc(op, a, v=0, gap_extra=0):
        g = pacing(rng, seq_now[0]) + gap_extra
        if prev_delay[0]:
            g = max(g, R.W + 1)
        g = max(g, 1)
        m.advance(g - 1)
        r = m.edge(op, a, v)
        prev_delay[0] = op == 'r' and R.is_delay(a)
        return r

    seq_now = [None]
    for run in range(runs):
        vals_run = []
        n_acc = 0
        last_seq = None
        for gi, g in enumerate(groups):
            s = seq_of[gi]
            seq_now[0] = s
            between = 0
            if s != last_seq and last_seq is not None and pacing is not pace_min:
                between = rng.choice([0, 0, 10, 5000, 3 * 10 ** 9])
            last_seq = s
            first = True
            for a, v in g["writes"]:
                acc('w', a, v, between if first else 0)
                first = False
                n_acc += 1
            vals = []
            for a, _ in g["reads"]:
                r = acc('r', a, 0, between if first else 0)
                first = False
                n_acc += 1
                vals.append(R.DELAY_VALUE if R.is_delay(a) else r[1])
            vals_run.append(vals)
            if status:
                done = {a for a, _ in g["reads"]}
                for a in STATUS_IDX:
                    if a in done:
                        continue
                    acc('r', a)
                    n_acc += 1
        out.append(vals_run)
        accesses.append(n_acc)
    return out, accesses


def pace_min(rng, s):
    return 1


def pace_16(rng, s):
    return 17


def pace_board(rng, s):
    return int(rng.gauss(440, 150)) if rng.random() < 0.97 else rng.randrange(1000, 200_000)


def pace_tail(rng, s):
    r = rng.random()
    if r < 0.6:
        return rng.randrange(1, 20)
    if r < 0.9:
        return rng.randrange(100, 5000)
    if r < 0.995:
        return rng.randrange(5000, 300_000)
    return rng.randrange(1_000_000, 10_000_000)


# ---------------------------------------------------------------------------
def main(path):
    rng = random.Random(SEED)
    groups = []          # dict(id, writes, reads=[(addr, check)])
    seq_of = []
    model = R.Model()    # 最小节奏，单遍，用于在构造时检查“能失败”
    model.edge(rst_n=0)
    last_read = {}       # 索引 -> 上一次读到的值（含 status）
    prev_delay = [False]

    def acc(op, a, v=0):
        if prev_delay[0]:
            model.advance(R.W)
        r = model.edge(op, a, v)
        prev_delay[0] = op == 'r' and R.is_delay(a)
        return r

    for s in range(1, N_SEQ + 1):
        tr = Track()
        ng = rng.choice([3, 3, 3, 4])
        for k in range(1, ng + 1):
            pos = "first" if k == 1 else "last" if k == ng else "mid"
            for attempt in range(20):
                snap = model.copy()
                pd_snap = prev_delay[0]
                tsnap = Track()
                tsnap.__dict__.update(tr.__dict__)
                writes, changed = plan_group(rng, tr, pos)
                if pos != "first" and (attempt > 0 or rng.random() < 0.85):
                    mk = marker_write(rng, tr)
                    if mk is not None:
                        # 标记写放在配置的位置：启动/使能和喂狗之前
                        idx = next((i for i, (a, v) in enumerate(writes)
                                    if (a == R.TMR_CTRL and v & 1) or (a == R.WDT_CTRL and v & 1)
                                    or a == R.WDT_FEED), len(writes))
                        writes.insert(idx, mk)
                        changed.append(mk[0])
                nd = rng.choice([1, 1, 1, 1, 1, 2, 2, 3])
                dly = rng.sample(range(R.DELAY_LO, R.DELAY_HI + 1), nd)
                cand = [R.TMR_CTRL, R.TMR_FLAGS, R.WDT_CTRL, R.WDT_FLAGS, R.WDT_RESETS,
                        R.TMR_COUNT, R.WDT_COUNT, R.TMR_PSC, R.TMR_CMP0, R.TMR_CMP1,
                        R.WDT_TIMEOUT]
                if pos == "first":
                    rd = [R.TMR_PSC, R.TMR_CMP0, R.TMR_CMP1, R.WDT_TIMEOUT, R.TMR_CTRL,
                          R.WDT_CTRL, R.TMR_FLAGS, R.WDT_FLAGS, R.WDT_RESETS, R.TMR_COUNT,
                          R.WDT_COUNT]
                else:
                    rd = list(dict.fromkeys(changed + rng.sample(cand, rng.randrange(2, 5))))
                if rng.random() < 0.03:
                    rd.append(rng.choice([R.ID, R.VERSION, R.WDT_FEED, rng.randrange(0x2000, 0x1FF00)]))
                rng.shuffle(rd)
                reads = [(a, ("exact",)) for a in dly]
                for a in rd:
                    c = classify(tr, a)
                    if c is not None:
                        reads.append((a, c))
                # 最小节奏下走一遍，检查“能失败”
                vals = []
                for a, v in writes:
                    acc('w', a, v)
                for a, c in reads:
                    r = acc('r', a)
                    vals.append(R.DELAY_VALUE if R.is_delay(a) else r[1])
                ok = False
                for (a, c), v in zip(reads, vals):
                    if c[0] == "exact" and not R.is_delay(a) and v not in (0, ALL64) \
                            and last_read.get(a, R.RESET_VALUES.get(a, 0)) != v:
                        ok = True
                if ok:
                    break
                model = snap            # 重来
                prev_delay[0] = pd_snap
                tr.__dict__.update(tsnap.__dict__)
            else:
                raise SystemExit(f"s{s:04d}_g{k}: 20 次都没凑出能失败的组")
            # 提交这一组：记下读到的值，走 status 读（不计入最小节奏：只增加时间）
            for (a, c), v in zip(reads, vals):
                last_read[a] = v
            for a in STATUS_IDX:
                if a not in {x for x, _ in reads}:
                    last_read[a] = model.read_value(a)
            # SO 在读之前已经停住
            if tr.tkind == "SO":
                tr.tkind = "stopped"
            groups.append({"id": f"s{s:04d}_g{k}", "writes": writes, "reads": reads})
            seq_of.append(s)

    # ---------------- 期望（最小节奏，3 遍）----------------
    base, acc_min = run_file(groups, seq_of, pace_min, random.Random(1), status=False)
    for run in (1, 2):
        if base[run] != base[0]:
            gi = next(i for i in range(len(groups)) if base[run][i] != base[0][i])
            raise SystemExit(f"最小节奏下第 {run + 1} 遍与第 1 遍不同：{groups[gi]['id']}")
    exp = base[0]

    # 范围
    def rng_of(gi, j):
        a, c = groups[gi]["reads"][j]
        v = exp[gi][j]
        if c[0] == "exact":
            return None
        if c[0] == "mono":
            return (v, c[1])
        if c[0] == "wrap":
            return (0, c[1])
        return (v, v + c[1])

    # ---------------- 5 种节奏验证 ----------------
    pacings = [("min", pace_min), ("spacing16", pace_16), ("board~440", pace_board),
               ("heavy_tail", pace_tail), ("near_1e9", None)]
    report = {}
    for nm, pf in pacings:
        if pf is None:
            # 每个序列拉到接近 1e9 拍：每次访问平均多等 (0.98e9 - 最小)/访问数
            per = {}
            for gi, g in enumerate(groups):
                s = seq_of[gi]
                per.setdefault(s, [0, 0])
                per[s][0] += len(g["writes"]) + len(g["reads"])
                per[s][1] += len(g["writes"]) + len(g["reads"]) + \
                    sum(R.W for a, _ in g["reads"] if R.is_delay(a))
            stretch = {s: max(1, int((0.98 * UPPER - v[1]) / v[0])) for s, v in per.items()}
            pf = lambda r, s: stretch[s]  # noqa: E731
        vals, accs = run_file(groups, seq_of, pf, random.Random(hash(nm) & 0xFFFF))
        bad = 0
        for run in range(RUNS):
            for gi, g in enumerate(groups):
                for j, (a, c) in enumerate(g["reads"]):
                    v = vals[run][gi][j]
                    rg = rng_of(gi, j)
                    if rg is None:
                        okv = v == exp[gi][j]
                    else:
                        okv = rg[0] <= v <= rg[1] and v <= R.M32
                    if not okv:
                        bad += 1
                        if bad <= 5:
                            print(f"节奏 {nm} 第 {run + 1} 遍 {g['id']} 读 {R.name(a)}：{v:#x}，"
                                  f"期望 {exp[gi][j]:#x} 范围 {rg}", file=sys.stderr)
        if bad:
            raise SystemExit(f"节奏 {nm}：{bad} 个读与期望不符")
        report[nm] = accs

    # ---------------- 能失败（循环地看：第 2 遍的第一组接在第 1 遍末尾）----------------
    last = {}
    for gi, g in enumerate(groups):   # 先走一遍，得到一遍末尾的状态
        for (a, c), v in zip(g["reads"], exp[gi]):
            last[a] = v
    sm = R.Model()
    sm.edge(rst_n=0)
    # status 的值：用最小节奏的模型再走一遍取（status 不比较，只用于“上一次读到的值”）
    st_after = []
    mm = R.Model()
    mm.edge(rst_n=0)
    pd = False
    for gi, g in enumerate(groups):
        for a, v in g["writes"]:
            if pd:
                mm.advance(R.W)
            mm.edge('w', a, v)
            pd = False
        for a, c in g["reads"]:
            if pd:
                mm.advance(R.W)
            mm.edge('r', a)
            pd = R.is_delay(a)
        if pd:
            mm.advance(R.W)
            pd = False
        st_after.append({a: mm.read_value(a) for a in STATUS_IDX})
    for a in STATUS_IDX:
        last[a] = st_after[-1][a]
    weak = []
    n_range = {"mono": 0, "wrap": 0, "ranged": 0}
    for gi, g in enumerate(groups):
        okg = False
        for (a, c), v in zip(g["reads"], exp[gi]):
            if c[0] != "exact":
                n_range[c[0]] += 1
            if c[0] == "exact" and not R.is_delay(a) and v not in (0, ALL64) and last.get(a) != v:
                okg = True
        if not okg:
            weak.append(g["id"])
        for (a, c), v in zip(g["reads"], exp[gi]):
            last[a] = v
        for a in STATUS_IDX:
            if a not in {x for x, _ in g["reads"]}:
                last[a] = st_after[gi][a]
    if weak:
        raise SystemExit(f"{len(weak)} 组在什么都不做的板子上不会失败：{weak[:5]}")

    # ---------------- 写文件 ----------------
    def hx(v):
        return f"0x{v:x}"

    out_groups = []
    for gi, g in enumerate(groups):
        reads = []
        for j, (a, c) in enumerate(g["reads"]):
            v = exp[gi][j]
            rg = rng_of(gi, j)
            if rg is None:
                reads.append([a, hx(v)])
            else:
                reads.append([a, hx(v), [{"mask": "0xffffffff", "ranges": [[hx(rg[0]), hx(rg[1])]]},
                                         {"mask": "0xffffffff00000000", "values": ["0x0"]}]])
        out_groups.append({"id": g["id"], "writes": [[a, hx(v)] for a, v in g["writes"]],
                           "reads": reads})
    doc = {"runs": RUNS, "groups": out_groups, "status": STATUS}
    text = json.dumps(doc, separators=(",", ":"))
    with open(path, "w") as f:
        f.write(text)
    n_seq = len(set(seq_of))
    per_seq = {}
    for s in seq_of:
        per_seq[s] = per_seq.get(s, 0) + 1
    n_delay = sum(1 for g in groups for a, _ in g["reads"] if R.is_delay(a))
    n_reads = sum(len(g["reads"]) for g in groups)
    n_writes = sum(len(g["writes"]) for g in groups)
    n_exact = sum(1 for g in groups for a, c in g["reads"] if c[0] == "exact" and not R.is_delay(a))
    print(json.dumps({
        "file": path, "sha256": hashlib.sha256(text.encode()).hexdigest(), "bytes": len(text),
        "sequences": n_seq, "groups": len(groups), "groups_per_seq_min": min(per_seq.values()),
        "groups_per_seq_max": max(per_seq.values()), "runs": RUNS,
        "writes_per_run": n_writes, "reads_per_run": n_reads, "delay_reads_per_run": n_delay,
        "delay_reads_per_group": round(n_delay / len(groups), 3),
        "exact_reads_per_run": n_exact, "range_reads_per_run": n_range,
        "masked_flag_bits": 0,
        "accesses_per_run_by_pacing": {k: v[0] for k, v in report.items()},
        "accesses_min_pacing_no_status": acc_min[0],
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(
        os.path.abspath(__file__)), "board_vectors.json"))
