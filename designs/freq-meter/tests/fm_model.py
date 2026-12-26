"""freq_meter 的 Python 参考模型，按合同 Conventions 独立写出（Verifier）。

两种写法：
- measure_cycles：逐拍定义（信号源逐拍求值、逐拍找上升沿/下降沿、按“上升沿和下降沿都在闸门内”判完整脉冲，
  宽度 = 下降沿拍号 − 上升沿拍号，即高电平拍数）。这是定义本身，慢。
- measure：闭式（第 k 周期的上升沿在 kN，下降沿在 kN+h_k），快；self_check() 拿它和逐拍定义逐例比对。

结果 (count, max_w, min_w, nopulse)。无完整脉冲时 max_w = min_w = 0、nopulse = 1。
"""
import random

N_MAX = 1 << 20
G_MAX = 1 << 24
MASK64 = (1 << 64) - 1


def legal(N, H, H2, P, G):
    """合同 ERR：按写入的完整 64 位无符号比较。"""
    return (2 <= N <= N_MAX and 1 <= H <= N - 1 and 1 <= H2 <= N - 1
            and 0 <= P <= N - 1 and 1 <= G <= G_MAX)


def sig_at(t, N, H, H2):
    """第 t 拍（t >= 0）信号源的电平；t < 0（重启前）按低电平。"""
    if t < 0:
        return 0
    k, ph = divmod(t, N)
    h = H if k % 2 == 0 else H2
    return 1 if ph < h else 0


def measure_cycles(N, H, H2, P, G):
    """逐拍定义。闸门 = 第 P 拍到第 P+G-1 拍。"""
    a, b = P, P + G - 1
    count = 0
    widths = []
    prev = sig_at(-1, N, H, H2)
    rise_t = None
    for t in range(0, b + 1):
        s = sig_at(t, N, H, H2)
        if s == 1 and prev == 0:           # 上升沿记在这一拍
            if a <= t <= b:
                count += 1
            rise_t = t
        elif s == 0 and prev == 1:         # 下降沿记在第一拍低电平
            if rise_t is not None and a <= rise_t <= b and a <= t <= b:
                widths.append(t - rise_t)  # 高电平拍数
            rise_t = None
        prev = s
    if widths:
        return count, max(widths), min(widths), 0
    return count, 0, 0, 1


def measure(N, H, H2, P, G):
    """闭式：上升沿在 kN（k>=0），第 k 个脉冲宽 h_k（偶 H、奇 H2），下降沿在 kN+h_k。"""
    a, b = P, P + G - 1
    k0 = -(-a // N)                 # 第一个落在闸门内的上升沿
    k1 = b // N
    count = max(0, k1 - k0 + 1)
    widths = []
    for parity, h in ((0, H), (1, H2)):
        k = k0 + ((parity - k0) % 2)  # >= k0、奇偶为 parity 的最小 k
        if b - h >= 0 and k * N + h <= b:
            widths.append(h)
    if widths:
        return count, max(widths), min(widths), 0
    return count, 0, 0, 1


def self_check(n_random=1500, seed=12345):
    """闭式对逐拍定义：小参数穷举 + 随机中等参数。返回比对的例数；不一致抛 AssertionError。"""
    n = 0
    for N in range(2, 8):
        for H in range(1, N):
            for H2 in range(1, N):
                for P in range(0, N):
                    for G in range(1, 4 * N + 3):
                        a = measure(N, H, H2, P, G)
                        c = measure_cycles(N, H, H2, P, G)
                        assert a == c, f"model mismatch N={N} H={H} H2={H2} P={P} G={G}: closed {a} cycles {c}"
                        n += 1
    rng = random.Random(seed)
    for _ in range(n_random):
        N = rng.randint(2, 300)
        H = rng.randint(1, N - 1)
        H2 = rng.randint(1, N - 1)
        P = rng.randint(0, N - 1)
        G = rng.randint(1, 3000)
        a = measure(N, H, H2, P, G)
        c = measure_cycles(N, H, H2, P, G)
        assert a == c, f"model mismatch N={N} H={H} H2={H2} P={P} G={G}: closed {a} cycles {c}"
        n += 1
    return n


def contract_examples():
    """合同里的两个例子，模型必须给出合同写的值。"""
    assert measure(10, 3, 5, 0, 22) == (3, 5, 3, 0), measure(10, 3, 5, 0, 22)
    assert measure(10, 3, 3, 0, 3) == (1, 0, 0, 1), measure(10, 3, 3, 0, 3)
    assert measure(10, 3, 3, 0, 4) == (1, 3, 3, 0), measure(10, 3, 3, 0, 4)
    assert measure_cycles(10, 3, 5, 0, 22) == (3, 5, 3, 0)
    assert measure_cycles(10, 3, 3, 0, 3) == (1, 0, 0, 1)
    assert measure_cycles(10, 3, 3, 0, 4) == (1, 3, 3, 0)


def h_of(k, H, H2):
    return H if k % 2 == 0 else H2


def align_cases(N, H, H2):
    """闸门边界对齐的点名情形：(标签, N, H, H2, P, G)，只留合法的。

    - 闸门第一拍落在 kN（P=0，k=0）和 kN+1（P=1）；
    - 闸门最后一拍落在第 k 周期最后一拍高电平（P+G-1 = kN+h_k-1，该脉冲不完整）
      和下降沿那一拍（P+G-1 = kN+h_k，完整），k 偶数和奇数各取；
    - 最后一拍落在下一个上升沿 (k+1)N（H 或 H2 为 N-1 时紧跟下降沿）。
    """
    out = []
    for P in (0, 1):
        for k in (1, 2, 3, 4):
            hk = h_of(k, H, H2)
            par = "even" if k % 2 == 0 else "odd"
            for tag, last in (("lasthigh", k * N + hk - 1), ("falltick", k * N + hk),
                              ("nextrise", (k + 1) * N), ("beforerise", (k + 1) * N - 1)):
                G = last - P + 1
                cfg = (N, H, H2, P, G)
                if G >= 1 and legal(*cfg):
                    out.append((f"align_N{N}_H{H}_H2{H2}_P{P}_k{k}{par}_{tag}",) + cfg)
    return out
