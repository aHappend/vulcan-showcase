"""wrr_arb 的 Python 参考模型（按 spec/architecture.md §6、合同“仲裁规则”一条）和共用激励。

测试（test_func / test_corner / test_onehot / test_rate / test_regs）和板测生成器
gen_board_vectors.py 都从这里取规则和激励；激励用固定种子的 random.Random，
所以每次运行、每个使用者得到的都是同一批数据。
"""
import random

N = 8
MAX_LEN = 4096
WORDS = MAX_LEN // 8

# 寄存器索引（spec §3）
REG_ID = 0
REG_CTRL = 1
REG_STATUS = 2
REG_LEN = 3
REG_WEIGHTS = 4
REG_RUN_COUNT = 5
REG_LAST_GRANTS = 6
REQ_BASE = 0x1000
GRANT_BASE = 0x2000
ID_VALUE = 0x5752524152420001

ST_BUSY = 0x1
ST_DONE = 0x2
ST_ERR = 0x4

# _FIRST[start][mask]：从 start 起循环（start, start+1, ... start+7 mod 8）第一个置位的路，没有则 -1
_FIRST = [[-1] * 256 for _ in range(N)]
for _st in range(N):
    for _m in range(256):
        for _k in range(N):
            _j = (_st + _k) % N
            if (_m >> _j) & 1:
                _FIRST[_st][_m] = _j
                break


def valid_mask(weights):
    """权重不为 0 的路的位图。"""
    return sum(1 << i for i in range(N) if weights[i])


def arbitrate(weights, reqs, stats=None):
    """逐拍授权向量（0 或独热）。状态在调用开始时为“没有持有者，s=0”（被接受的 START）。

    stats（dict，可选）累计规则各分支被走到的次数：
      hold      规则 (1)：持有者有效且 c < w[h]，继续授权
      exhaust   持有者有效但 c == w[h]，从 h+1 找（wrap_self：最后绕回 h 自己）
      drop      有持有者、持有者这拍无效，但别的路有效
      end_idle  有持有者、这拍没有任何有效路：这一轮结束，s = h+1
      none_free 没有持有者、也没有有效路
      new       没有持有者，从 s 找到一路
    """
    vm = valid_mask(weights)
    has = False
    h = 0
    c = 0
    s = 0
    out = []
    for r in reqs:
        v = r & vm
        if has and (v >> h) & 1 and c < weights[h]:
            c += 1
            out.append(1 << h)
            if stats is not None:
                stats["hold"] = stats.get("hold", 0) + 1
            continue
        st = (h + 1) % N if has else s
        j = _FIRST[st][v]
        if stats is not None:
            if has and (v >> h) & 1:
                key = "exhaust"
                if j == h:
                    stats["wrap_self"] = stats.get("wrap_self", 0) + 1
            elif has and v:
                key = "drop"
            elif has:
                key = "end_idle"
            elif v:
                key = "new"
            else:
                key = "none_free"
            stats[key] = stats.get(key, 0) + 1
        if j >= 0:
            has = True
            h = j
            c = 1
            out.append(1 << j)
        else:
            if has:
                has = False
                s = (h + 1) % N
            out.append(0)
    return out


def weights_word(weights):
    return sum((weights[i] & 0xF) << (4 * i) for i in range(N))


def nwords(length):
    return (length + 7) // 8


def req_words(reqs, tail=None):
    """把逐拍请求排成 REQ 字：第 8k+j 拍在字 k 的 [8j+7:8j]。tail 给最后一个字里第 LEN 拍及以后的字节（默认 0）。"""
    L = len(reqs)
    beats = list(reqs)
    pad = nwords(L) * 8 - L
    if pad:
        if tail is None:
            beats += [0] * pad
        else:
            beats += [tail[i % len(tail)] for i in range(pad)]
    words = []
    for k in range(nwords(L)):
        w = 0
        for j in range(8):
            w |= (beats[8 * k + j] & 0xFF) << (8 * j)
        words.append(w)
    return words


def unpack_beats(words, length):
    out = []
    for k in range(nwords(length)):
        w = words[k]
        for j in range(8):
            if 8 * k + j < length:
                out.append((w >> (8 * j)) & 0xFF)
    return out


def last_word_mask(length):
    """最后一个 GRANT 字里属于第 0..LEN-1 拍的位。"""
    used = length - 8 * (nwords(length) - 1)
    return (1 << (8 * used)) - 1


def popcount(x):
    return bin(x).count("1")


# ---------------------------------------------------------------- 自检（用户例子与手算例子）
_W33 = [3, 3, 0, 0, 0, 0, 0, 0]
assert arbitrate(_W33, [0b11, 0b10, 0b11, 0b11, 0b11]) == [1, 2, 2, 2, 1], "用户例子 A 不对"
assert arbitrate(_W33, [0b01, 0b00, 0b11]) == [1, 0, 2], "例子 {0},{},{0,1} 不对"
# 权重全 1、全请求：依次 0..7 轮转
assert arbitrate([1] * 8, [0xFF] * 10) == [1 << (i % 8) for i in range(10)]
# w0=2、w5=7，{0,5} 一直请求：0,0,5x7,0,0
assert arbitrate([2, 0, 0, 0, 0, 7, 0, 0], [0x21] * 11) == [1, 1] + [0x20] * 7 + [1, 1]
# 单路一直请求、超过权重：绕回自己，一直授权
assert arbitrate([0, 0, 0, 2, 0, 0, 0, 0], [0x08] * 5) == [0x08] * 5
# 权重 0 的路请求：没有授权
assert arbitrate([0] * 8, [0xFF] * 4) == [0] * 4
# 持有者 2 用了 2 次后停一拍（别人请求）：轮到 3；再回来从 3+1 找
assert arbitrate([3] * 8, [0x0C, 0x0C, 0x08, 0x0C]) == [0x04, 0x04, 0x08, 0x08]
# 整拍无请求结束一轮：s = h+1
assert arbitrate([3] * 8, [0x0C, 0x00, 0x0C]) == [0x04, 0, 0x08]


# ---------------------------------------------------------------- 激励
class Case:
    __slots__ = ("name", "weights", "reqs", "tail", "literal", "kind")

    def __init__(self, name, weights, reqs, tail=None, literal=None, kind=""):
        assert len(weights) == N and all(0 <= w <= 15 for w in weights), name
        assert 1 <= len(reqs) <= MAX_LEN, name
        self.name = name
        self.weights = list(weights)
        self.reqs = list(reqs)
        self.tail = tail          # 最后一个 REQ 字里第 LEN 拍以后的字节（垃圾值，设计不得使用）
        self.literal = literal    # 用户确认的逐拍授权（若有）
        self.kind = kind


DENSITIES = [0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95]


def bernoulli(rng, length, ps):
    out = []
    rnd = rng.random
    for _ in range(length):
        r = 0
        for i in range(N):
            if rnd() < ps[i]:
                r |= 1 << i
        out.append(r)
    return out


def markov(rng, length, mean_on, mean_off):
    """每路独立的开/关段：开段、关段长度近似几何分布，均值 mean_on[i]、mean_off[i]。"""
    state = [rng.random() < 0.5 for _ in range(N)]
    out = []
    rnd = rng.random
    p_off = [1.0 / max(1.0, m) for m in mean_on]
    p_on = [1.0 / max(1.0, m) for m in mean_off]
    for _ in range(length):
        r = 0
        for i in range(N):
            if state[i]:
                r |= 1 << i
                if rnd() < p_off[i]:
                    state[i] = False
            else:
                if rnd() < p_on[i]:
                    state[i] = True
        out.append(r)
    return out


REQ_MODES = ["uniform_p", "per_path_p", "bursty_short", "high", "low", "half", "bursty_long", "mixed_extreme"]
W_MODES = ["uniform_0_15", "nonzero_1_15", "small_0_3", "zero_heavy"]


def random_weights(rng, wmode):
    if wmode == "uniform_0_15":
        w = [rng.randint(0, 15) for _ in range(N)]
    elif wmode == "nonzero_1_15":
        w = [rng.randint(1, 15) for _ in range(N)]
    elif wmode == "small_0_3":
        w = [rng.choice([0, 1, 1, 2, 2, 3, 3]) for _ in range(N)]
    else:  # zero_heavy
        w = [0 if rng.random() < 0.4 else rng.randint(1, 15) for _ in range(N)]
    if not any(w):
        w[rng.randrange(N)] = rng.randint(1, 15)
    return w


def random_reqs(rng, mode, length, idx):
    if mode == "uniform_p":
        p = DENSITIES[idx % len(DENSITIES)]
        return bernoulli(rng, length, [p] * N)
    if mode == "per_path_p":
        return bernoulli(rng, length, [rng.choice(DENSITIES) for _ in range(N)])
    if mode == "bursty_short":
        return markov(rng, length, [rng.uniform(1, 6) for _ in range(N)], [rng.uniform(1, 8) for _ in range(N)])
    if mode == "high":
        return bernoulli(rng, length, [rng.uniform(0.85, 0.95) for _ in range(N)])
    if mode == "low":
        return bernoulli(rng, length, [rng.uniform(0.05, 0.15) for _ in range(N)])
    if mode == "half":
        return [rng.getrandbits(8) for _ in range(length)]
    if mode == "bursty_long":
        return markov(rng, length, [rng.uniform(8, 40) for _ in range(N)], [rng.uniform(2, 30) for _ in range(N)])
    # mixed_extreme：每路要么几乎不请求、要么几乎一直请求、要么从不请求
    return bernoulli(rng, length, [rng.choice([0.0, 0.05, 0.5, 0.95]) for _ in range(N)])


FUNC_SEED = 0x57524152_0001
FUNC_SEGMENTS = 256          # 256 x 4096 = 1,048,576 拍


def func_cases(n=FUNC_SEGMENTS, seed=FUNC_SEED, prefix="func"):
    """FUNC 的随机段：LEN=4096，请求方式 8 种 × 权重方式 4 种轮换。"""
    rng = random.Random(seed)
    cases = []
    for idx in range(n):
        mode = REQ_MODES[idx % len(REQ_MODES)]
        wmode = W_MODES[(idx // len(REQ_MODES)) % len(W_MODES)]
        w = random_weights(rng, wmode)
        reqs = random_reqs(rng, mode, MAX_LEN, idx // len(REQ_MODES))
        cases.append(Case(f"{prefix}_{idx:03d}", w, reqs, kind=f"{mode}/{wmode}"))
    return cases


def single_path_reqs(rng, weights, length, paths=None, min_rounds=3):
    """每拍最多一路请求：一路单独请求一段（段长有 <= 权重的，也有 > 权重的），段与段之间夹 0..4 拍全无请求。"""
    out = []
    paths = list(range(N)) if paths is None else list(paths)
    k = 0
    while len(out) < length:
        order = paths[:]
        rng.shuffle(order)
        for i in order:
            w = max(1, weights[i])
            over = (k // len(paths)) % 2 == 1 if k < 2 * len(paths) * min_rounds else rng.random() < 0.5
            n = rng.randint(w + 1, w + 6) if over else rng.randint(1, w)
            out += [1 << i] * n
            out += [0] * rng.choice([0, 1, 1, 2, 3, 4])
            k += 1
    return out[:length]


def holder_stop_reqs():
    """持有者用了 c（< w=4）次后停请求（别的路仍请求），以及整拍无请求结束一轮，8 路各走一遍。"""
    out = []
    for h in range(N):
        o = (h + 3) % N
        for c in range(1, 4):
            out += [(1 << h) | (1 << o)] * c      # h 拿到授权（从 s 或 h-1 之后找到）
            out += [1 << o]                        # h 停一拍：轮到 o
            out += [0]                             # 整拍无请求：o 的一轮结束，s = o+1
            out += [(1 << h) | (1 << o)] * 2       # 从 o+1 找
            out += [0xFF] * 2
    return out


def corner_cases(seed=0x57524152_0C0C):
    rng = random.Random(seed)
    cs = []
    # 用户确认的例子
    cs.append(Case("user_ex1", _W33, [0b11, 0b10, 0b11, 0b11, 0b11], literal=[1, 2, 2, 2, 1], kind="user"))
    cs.append(Case("user_ex2", _W33, [0b01, 0b00, 0b11], literal=[1, 0, 2], kind="user"))
    # 全请求
    cs.append(Case("allreq_rand_w", [rng.randint(1, 15) for _ in range(N)], [0xFF] * MAX_LEN, kind="allreq"))
    cs.append(Case("allreq_mixed_w", [rng.randint(0, 15) for _ in range(7)] + [0], [0xFF] * 1024, kind="allreq"))
    # 单路请求，每一路各一次
    for i in range(N):
        w = [rng.randint(1, 15) for _ in range(N)]
        cs.append(Case(f"single_{i}", w, single_path_reqs(rng, w, 512, paths=[i], min_rounds=8), kind="single"))
    # 8 路的单路请求放在同一段（BOARD_SINGLE 的形状）
    w = [rng.randint(1, 15) for _ in range(N)]
    cs.append(Case("single_all", w, single_path_reqs(rng, w, MAX_LEN), kind="single"))
    # 权重全 0
    cs.append(Case("zero_w_allreq", [0] * N, [0xFF] * MAX_LEN, kind="zero"))
    cs.append(Case("zero_w_random", [0] * N, [rng.getrandbits(8) for _ in range(1024)], kind="zero"))
    # 权重全 1
    cs.append(Case("w1_allreq", [1] * N, [0xFF] * 1024, kind="w1"))
    cs.append(Case("w1_random", [1] * N, random_reqs(rng, "half", MAX_LEN, 0), kind="w1"))
    # 权重全 15
    cs.append(Case("w15_allreq", [15] * N, [0xFF] * MAX_LEN, kind="w15"))
    cs.append(Case("w15_bursty", [15] * N, random_reqs(rng, "bursty_long", MAX_LEN, 0), kind="w15"))
    # 权重 0 和非 0 混合
    wm = [0, 5, 0, 15, 1, 0, 7, 2]
    cs.append(Case("mixed_allreq", wm, [0xFF] * 1024, kind="mixed"))
    cs.append(Case("mixed_random", wm, random_reqs(rng, "half", MAX_LEN, 0), kind="mixed"))
    # 只有权重 0 的路请求的拍，和有效请求交替
    zr = [0x25 if (k // 3) % 2 == 0 else (0x25 | (1 << rng.choice([1, 3, 4, 6, 7]))) for k in range(1024)]
    cs.append(Case("mixed_zero_paths_only", wm, zr, kind="mixed"))
    # 两路不同权重交替
    cs.append(Case("two_paths_2_7", [2, 0, 0, 0, 0, 7, 0, 0], [0x21] * 1024, kind="mixed"))
    # 持有者中途停请求、整拍无请求
    cs.append(Case("holder_stop", [4] * N, holder_stop_reqs(), kind="holder_stop"))
    cs.append(Case("holder_stop_rand", [rng.randint(1, 15) for _ in range(N)],
                   random_reqs(rng, "bursty_short", MAX_LEN, 0), kind="holder_stop"))
    idle = [0 if rng.random() < 0.3 else rng.getrandbits(8) for _ in range(MAX_LEN)]
    cs.append(Case("idle_beats", [rng.randint(0, 15) for _ in range(N)], idle, kind="idle"))
    cs.append(Case("idle_restart_s", [3] * N, [0x0C, 0x00, 0x0C, 0x0C, 0x00, 0x81, 0x81, 0, 0x81], kind="idle"))
    # LEN=1
    wl = [rng.randint(1, 15) for _ in range(N)]
    cs.append(Case("len1_none", wl, [0x00], tail=[0xFF], kind="len1"))
    cs.append(Case("len1_p7", wl, [0x80], tail=[0xFF], kind="len1"))
    cs.append(Case("len1_all", wl, [0xFF], tail=[0xFF], kind="len1"))
    cs.append(Case("len1_w0_zero", [0] + wl[1:], [0x81], tail=[0x01], kind="len1"))
    # LEN=1024、4096 以及非 8 的倍数的长度（最后一个 REQ 字的尾部字节填垃圾）
    cs.append(Case("len1024", [rng.randint(0, 15) for _ in range(N)], random_reqs(rng, "per_path_p", 1024, 0), kind="len1024"))
    cs.append(Case("len4096", [rng.randint(0, 15) for _ in range(N)], random_reqs(rng, "per_path_p", 4096, 0), kind="len4096"))
    for L in (2, 7, 8, 9, 13, 1023, 1025, 4095):
        cs.append(Case(f"len{L}", [rng.randint(1, 15) for _ in range(N)], random_reqs(rng, "half", L, 0),
                       tail=[0xFF, 0x5A, 0xA5], kind="len_odd"))
    return cs


def describe(cases):
    """激励的统计：拍数、请求密度、规则各分支被走到的次数。"""
    st = {}
    beats = 0
    req_bits = 0
    idle_beats = 0
    granted = 0
    zero_w_paths = 0
    for c in cases:
        g = arbitrate(c.weights, c.reqs, st)
        beats += len(c.reqs)
        req_bits += sum(popcount(r) for r in c.reqs)
        idle_beats += sum(1 for r in c.reqs if r == 0)
        granted += sum(1 for x in g if x)
        zero_w_paths += sum(1 for w in c.weights if w == 0)
    return {
        "cases": len(cases),
        "beats": beats,
        "mean_req_density": round(req_bits / (8 * beats), 4) if beats else 0,
        "idle_beat_share": round(idle_beats / beats, 4) if beats else 0,
        "grant_share": round(granted / beats, 4) if beats else 0,
        "zero_weight_paths": zero_w_paths,
        "branches": dict(sorted(st.items())),
    }
