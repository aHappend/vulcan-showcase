#!/usr/bin/env python3
"""参考模型对照 spec §5.5 结论的自检（不是 cocotb 测试；python3 tests/model_selfcheck.py）。

1. RX_TOL：对端 ε ∈ {−5%, 0, +5%, 随机}、随机相位、最小间隔 3P 的背靠背帧，接收器模型逐字节收对、n 对、r=0、无效 0。
   DIV 16、17：全部 256 个单字节值 × 64 个相位 × ε 两端；另有 1024 字节帧。
2. INJECT 保证条件内：每个翻转恰好 +1，字节数不变，被翻的位记 0、其余不变。
3. 发送波形 tx_expect 与回环电平 loop_levels 一致。
4. 负对照：模型确实会因条件外翻转出错（统计出 n≠N、r>0、分裂、无效数）。
"""
import random
import sys
import time
from fractions import Fraction as F

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import mc_model as m  # noqa: E402

EPS = {"-5%": F(-1, 20), "0": F(0), "+5%": F(1, 20)}
fails = []


def check_peer(D, eps, frames, rng, gap_extra=False):
    P = F(D) / (1 + eps)
    t = F(rng.randrange(20, 40)) + F(rng.randrange(1000), 1000)
    trans = []
    for data in frames:
        tr, tend = m.peer_trans(data, P, t)
        trans += tr
        t = tend + 3 * P + (F(rng.randrange(0, 5 * D)) if gap_extra else 0)
    rx = m.Receiver(D)
    rx.feed(trans)
    got = rx.finish()
    ok = len(got) == len(frames) and rx.invalid == 0 and all(
        g["bytes"] == list(d) and g["n"] == len(d) and g["r"] == 0 for g, d in zip(got, frames))
    if not ok:
        fails.append((D, eps, [len(f) for f in frames], [(g["n"], g["r"]) for g in got], rx.invalid))
    return ok


def main():
    t_start = time.time()
    rng = random.Random(20261226)
    n_frames = 0
    # 1a. DIV 16、17：全部单字节 × 64 相位 × ε 两端和 0
    for D in (16, 17):
        for eps in EPS.values():
            P = F(D) / (1 + eps)
            for ph in range(64):
                trans = []
                t = F(30) + F(ph, 64)
                for b in range(256):
                    tr, tend = m.peer_trans([b], P, t)
                    trans += tr
                    t = tend + 3 * P
                rx = m.Receiver(D)
                rx.feed(trans)
                got = rx.finish()
                n_frames += 256
                if [g["bytes"] for g in got] != [[b] for b in range(256)] or rx.invalid or any(g["r"] for g in got):
                    fails.append(("exh", D, eps, ph))
    # 1b. 1024 字节帧 + 背靠背短帧，DIV 16、17，±5%、0
    for D in (16, 17):
        for eps in EPS.values():
            for _ in range(3):
                frames = [bytes(rng.randrange(256) for _ in range(1024))]
                frames += [bytes(rng.randrange(256) for _ in range(rng.randint(1, 8))) for _ in range(6)]
                frames += [b"\x00", b"\xff", b"\x55", b"\xaa", bytes(1024)]
                check_peer(D, eps, frames, rng)
                n_frames += len(frames)
    # 1c. 其它 DIV（含 65535 的短帧），ε 两端、0 和随机
    for D in (18, 19, 20, 21, 23, 31, 32, 33, 63, 64, 99, 100, 101, 255, 256, 1000, 1001, 4097, 30001, 65534, 65535):
        epss = list(EPS.values()) + [F(rng.randint(-5000, 5000), 100000) for _ in range(3)]
        for eps in epss:
            nmax = 64 if D <= 1001 else 2
            frames = [bytes(rng.randrange(256) for _ in range(rng.randint(1, nmax))) for _ in range(4)]
            frames += [b"\x00", b"\xff"]
            check_peer(D, eps, frames, rng, gap_extra=rng.random() < 0.5)
            n_frames += len(frames)
    # 1d. 随机 DIV 16..65535 抽样
    for _ in range(300):
        D = rng.choice([rng.randint(16, 200), rng.randint(16, 65535)])
        eps = rng.choice(list(EPS.values()) + [F(rng.randint(-5000, 5000), 100000)])
        frames = [bytes(rng.randrange(256) for _ in range(rng.randint(1, 4))) for _ in range(3)]
        check_peer(D, eps, frames, rng)
        n_frames += 3
    print(f"[RX_TOL] 帧 {n_frames}，失败 {len(fails)}")

    # 2. INJECT 保证条件内
    n_inj = 0
    inj_fail = []
    for _ in range(4000):
        D = rng.choice([16, 17, 18, 19, 20, 33, 100, 101, rng.randint(16, 300)])
        N = rng.choice([1, 2, 3, rng.randint(1, 40)])
        data = [rng.randrange(256) for _ in range(N)]
        B = 8 * N + 1
        cand = list(range(1, 8 * N))  # 数据位 1..8N-1（不含最后一个数据位 8N）
        rng.shuffle(cand)
        bits = []
        for k in cand:
            if len(bits) >= rng.randint(1, 8):
                break
            if all(abs(k - b) >= 2 for b in bits):
                bits.append(k)
        flips = [(2 * k + rng.randint(0, 1), 1) for k in bits]
        while len(flips) < 8:
            flips.append((rng.randrange(65536), 0))
        rng.shuffle(flips)
        assert m.flips_guaranteed(N, flips) == set(bits)
        frames, inv = m.rx_loop_frame(D, data, flips)
        want, winv = m.guaranteed_expect(data, set(bits))
        n_inj += 1
        if len(frames) != 1 or frames[0]["bytes"] != want or frames[0]["n"] != N or frames[0]["r"] != 0 or inv != winv:
            inj_fail.append((D, N, data, flips, [(f["n"], f["r"], f["bytes"]) for f in frames], inv))
    # 边界：只翻半位 2、3（第一个数据位）和 2B-3、2B-4（倒数第二个数据位）
    for D in (16, 17, 100, 65535):
        for N in (1, 2, 1024 if D < 100 else 1):
            B = 8 * N + 1
            for p in (2, 3, 2 * B - 4, 2 * B - 3):
                for byte in (0x00, 0xFF, 0x55, 0xAA):
                    data = [byte] * N
                    flips = [(p, 1)] + [(0, 0)] * 7
                    frames, inv = m.rx_loop_frame(D, data, flips)
                    want, winv = m.guaranteed_expect(data, {p // 2})
                    n_inj += 1
                    if len(frames) != 1 or frames[0]["bytes"] != want or inv != 1 or frames[0]["r"] != 0:
                        inj_fail.append(("edge", D, N, p, byte))
    print(f"[INJECT 保证条件] 帧 {n_inj}，失败 {len(inj_fail)}")
    for x in inj_fail[:5]:
        print("   ", x)

    # 3. 发送波形与回环电平一致；无翻转回环收对
    tx_fail = 0
    for _ in range(200):
        D = rng.randint(16, 70)
        N = rng.randint(1, 5)
        data = [rng.randrange(256) for _ in range(N)]
        lv = m.loop_levels(D, data, [(0, 0)] * 8)
        for t in range(-3, (8 * N + 1) * D + 3):
            act, line, half = m.tx_expect(D, data, t)
            if act:
                if line != lv[half]:
                    tx_fail += 1
        frames, inv = m.rx_loop_frame(D, data, [(0, 0)] * 8)
        if len(frames) != 1 or frames[0]["bytes"] != data or inv:
            tx_fail += 1
    print(f"[TX/回环无翻转] 失败 {tx_fail}")

    # 4. 负对照：条件外翻转的统计
    stats = {"n!=N": 0, "r>0": 0, "split": 0, "n0": 0, "inv": 0, "frames": 0}
    for _ in range(2000):
        D = rng.choice([16, 17, 20, 100])
        N = rng.randint(1, 20)
        data = [rng.randrange(256) for _ in range(N)]
        B = 8 * N + 1
        flips = [(rng.randrange(2 * B + 4), rng.randint(0, 1)) for _ in range(8)]
        frames, inv = m.rx_loop_frame(D, data, flips)
        stats["frames"] += 1
        stats["inv"] += inv
        stats["split"] += len(frames) > 1
        stats["n0"] += sum(f["n"] == 0 for f in frames)
        stats["r>0"] += sum(f["r"] > 0 for f in frames)
        stats["n!=N"] += (len(frames) != 1 or frames[0]["n"] != N)
    print(f"[条件外随机翻转] {stats}")
    assert stats["split"] > 0 and stats["r>0"] > 0 and stats["inv"] > 0, "负对照没有出现异常结果"

    print(f"用时 {time.time() - t_start:.1f} s")
    for x in fails[:5]:
        print("FAIL", x)
    ok = not fails and not inj_fail and not tx_fail
    print("自检", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
