#!/usr/bin/env python3
"""生成板测向量 tests/board_vectors.json（BOARD 和 REPLAY 用同一份），期望值由 tests/mc_model.py 算出。

形状按 spec §8：
- 第 0 组 regmap_reject：不写别的，只写一次必然被拒的 TX_START=1（TX FIFO 空，LEVEL），
  reads 读 ID、VERSION、LAST_REJ；first 放各寄存器的复位值，按这组做完后的状态写（STATUS 带 START_REJ，
  LAST_REJ=4；first 在本组读之后才读）；deltas CNT_START_REJ +1。
- 之后每帧一组：写 CLEAR=1、CTRL=1、DIV、FLIP0..7（8 个都写，不启用的也给位置）、N 次 TX_DATA、TX_START=N；
  poll STATUS.IDLE（mask 0x80，most_reads (8N+4)·D+1000）；按模型逐帧读 RX_LEN 和它的 RX_DATA，
  再读 RX_LEVEL、TX_DIV_ACTIVE、STATUS（精确）；deltas 六个计数器按模型，CNT_TX_FRAMES 恒为 +1。
规模按合同假设：约 500 帧，DIV 16、17、20、100（另加 18、19、23、33、64），约 1/3 带翻转（条件内外都有），
每种 DIV 都有长度 1 和 1024 的帧。固定种子；打印并断言覆盖和模型统计。

用法：python3 tests/gen_board_vectors.py [输出路径]
"""
import hashlib
import json
import os
import random
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inject_cases as ic  # noqa: E402
import mc_model as m  # noqa: E402

SEED = 20261226
R = m.REG
MAIN_DIVS = [16, 17, 20, 100]
EXTRA_DIVS = [18, 19, 23, 33, 64]
FLIP_KINDS = {"guaranteed": 51, "start": 15, "last": 15, "out_of_range": 15, "duplicate": 15,
              "adjacent": 15, "both_halves": 15, "random8": 12, "flat": 12}
N_FRAMES = 500


def h(v):
    return f"0x{v:x}"


def plan(rng):
    """每帧 (D, N, kind)；kind 为 None 表示不启用翻转（但 FLIP 给帧内的位置、EN=0）。"""
    frames = []
    for D in MAIN_DIVS + EXTRA_DIVS:
        frames += [(D, 1, None), (D, 1024, None)]
    frames += [(16, 1024, "guaranteed"), (17, 1024, "random8"), (16, 1, "guaranteed"), (17, 1, "start"),
               (20, 1, "last"), (100, 1, "guaranteed"), (100, 2, "adjacent")]
    kinds = []
    for k, n in FLIP_KINDS.items():
        kinds += [k] * n
    have = Counter(f[2] for f in frames if f[2])
    for k, c in have.items():
        for _ in range(c):
            kinds.remove(k)
    rest = N_FRAMES - len(frames)
    kinds += [None] * (rest - len(kinds))
    rng.shuffle(kinds)
    for kind in kinds:
        r = rng.random()
        if r < 0.27:
            D = 16
        elif r < 0.54:
            D = 17
        elif r < 0.74:
            D = 20
        elif r < 0.84:
            D = 100
        else:
            D = rng.choice(EXTRA_DIVS)
        if kind is not None and rng.random() < 0.5:
            N = rng.randint(1, 64)
        else:
            N = rng.randint(1, 1024)
        frames.append((D, N, kind))
    rng.shuffle(frames)
    return frames


def rand_data(rng, n):
    r = rng.random()
    if r < 0.05:
        return [0x00] * n
    if r < 0.10:
        return [0xFF] * n
    if r < 0.14:
        return [rng.choice([0x55, 0xAA]) for _ in range(n)]
    return [rng.randrange(256) for _ in range(n)]


def main(out_path):
    rng = random.Random(SEED)
    model = m.Top()
    groups = []

    # ---- 第 0 组：复位值 + 必拒的 TX_START
    model.write(R["TX_START"], 1)
    assert model.last_rej == m.REJ_LEVEL
    first = []
    for n in ["CTRL", "DIV"] + [f"FLIP{k}" for k in range(8)] + ["STATUS", "TX_LEVEL", "RX_LEVEL",
                                                                   "TX_DIV_ACTIVE"]:
        first.append([R[n], h(model.read(R[n]))])
    for c in m.COUNTERS:
        if c != "CNT_START_REJ":
            first.append([R[c], h(model.cnt[c])])
    assert int(first[10][1], 16) == 0xB4 | m.ST_START_REJ
    groups.append({"id": "regmap_reject",
                   "writes": [[R["TX_START"], h(1)]],
                   "reads": [[R["ID"], h(0x4D414E43)], [R["VERSION"], h(2)], [R["LAST_REJ"], h(m.REJ_LEVEL)]],
                   "first": first,
                   "deltas": [[R["CNT_START_REJ"], 1]]})

    # ---- 帧组
    fr = plan(rng)
    st = Counter()
    per_div = Counter()
    per_div_len = Counter()
    kinds_seen = Counter()
    tags_seen = Counter()
    cycles = 0
    accesses = 0
    for i, (D, N, kind) in enumerate(fr):
        data = rand_data(rng, N)
        flips = None
        if kind == "flat":
            flips = ic.make_flat(rng, data, rng.choice([4, 5, 5, 6, 7]))
            assert flips is not None
        elif kind:
            flips = ic.make(rng, kind, N)
        else:
            flips = ic.make(rng, "disabled_only", N)
        for t in ic.classify(N, flips, data):
            tags_seen[t] += 1
        kinds_seen[kind or "none"] += 1
        per_div[D] += 1
        if N in (1, 1024):
            per_div_len[(D, N)] += 1
        c0 = dict(model.cnt)
        writes = [[R["CLEAR"], h(1)], [R["CTRL"], h(1)], [R["DIV"], h(D)]]
        writes += [[R[f"FLIP{k}"], h((p & 0xFFFF) | (e << 16))] for k, (p, e) in enumerate(flips)]
        writes += [[R["TX_DATA"], h(b)] for b in data]
        writes += [[R["TX_START"], h(N)]]
        for a, v in writes:
            rej = model.write(a, int(v, 16))
            assert not rej
        info = model.run_frame()
        reads = []
        while model.rxl:
            reads.append([R["RX_LEN"], h(model.read(R["RX_LEN"]))])
            n = int(reads[-1][1], 16) & 0x7FF
            for _ in range(n):
                reads.append([R["RX_DATA"], h(model.read(R["RX_DATA"]))])
        assert not model.rxd
        reads.append([R["RX_LEVEL"], h(model.read(R["RX_LEVEL"]))])
        reads.append([R["TX_DIV_ACTIVE"], h(D)])
        stv = model.status()
        assert stv & ~m.ST_RX_DROP == 0xF4, f"组 {i}：模型 STATUS 0x{stv:x}"
        reads.append([R["STATUS"], h(stv)])
        deltas = []
        for c in ("CNT_TX_FRAMES", "CNT_RX_FRAMES", "CNT_INVALID", "CNT_RESID", "CNT_RX_BYTES", "CNT_RX_DROP"):
            deltas.append([R[c], (model.cnt[c] - c0[c]) & m.MASK32])
        assert deltas[0][1] == 1
        groups.append({"id": f"f{i:03d}_d{D}_n{N}" + (f"_{kind}" if kind else ""),
                       "writes": writes,
                       "poll": [{"register": R["STATUS"], "expect": h(0x80), "mask": h(0x80),
                                 "most_reads": (8 * N + 4) * D + 1000}],
                       "reads": reads,
                       "deltas": deltas})
        rx = info["rx"]
        st["frames"] += 1
        st["flip_frames"] += kind is not None
        st["rx_frames"] += len(rx)
        st["invalid"] += info["invalid"]
        st["resid_frames"] += sum(f["r"] > 0 for f in rx)
        st["split_tx_frames"] += len(rx) > 1
        st["n0_frames"] += sum(f["n"] == 0 for f in rx)
        st["dropped_frames"] += sum(f["dropped"] for f in rx)
        st["n_differs"] += len(rx) != 1 or rx[0]["n"] != N
        st["bytes_sent"] += N
        st["guaranteed_frames"] += m.flips_guaranteed(N, flips) is not None and kind is not None
        cycles += (8 * N + 4) * D
        accesses += len(writes) + len(reads) + 16 + 6 * 2

    doc = {"runs": 3, "groups": groups,
           "status": {n: R[n] for n in m.STATUS_REGS}}
    text = json.dumps(doc, separators=(",", ":"))
    with open(out_path, "w") as f:
        f.write(text)
    sha = hashlib.sha256(text.encode()).hexdigest()

    summary = {
        "seed": SEED, "groups": len(groups), "frames": st["frames"],
        "frames_per_div": dict(sorted(per_div.items())),
        "len1_len1024_per_div": {f"{d}": [per_div_len[(d, 1)], per_div_len[(d, 1024)]] for d in sorted(per_div)},
        "flip_frames": st["flip_frames"], "flip_fraction": round(st["flip_frames"] / st["frames"], 3),
        "flip_kinds_planned": {k: v for k, v in kinds_seen.items()},
        "flip_tags": dict(tags_seen),
        "model": {k: st[k] for k in ("rx_frames", "invalid", "resid_frames", "split_tx_frames", "n0_frames",
                                     "dropped_frames", "n_differs", "guaranteed_frames", "bytes_sent")},
        "approx_cycles_per_run": cycles, "approx_accesses_per_run_without_polls": accesses,
        "vectors_sha256": sha, "bytes": len(text),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))

    # ---- 覆盖断言
    assert 480 <= st["frames"] <= 520, st["frames"]
    for d in MAIN_DIVS + EXTRA_DIVS:
        assert per_div_len[(d, 1)] >= 1 and per_div_len[(d, 1024)] >= 1, f"DIV {d} 缺长度 1 或 1024 的帧"
    for d in MAIN_DIVS:
        assert per_div[d] >= 30, f"DIV {d} 只有 {per_div[d]} 帧"
    assert 0.28 <= st["flip_frames"] / st["frames"] <= 0.40, st["flip_frames"]
    for t in ("guaranteed", "start", "last", "out_of_range", "duplicate", "adjacent", "both_halves", "flat5+"):
        assert tags_seen[t] >= 10, f"翻转类别 {t} 只有 {tags_seen[t]} 帧"
    for k in ("invalid", "resid_frames", "split_tx_frames", "n0_frames", "n_differs"):
        assert st[k] > 0, f"模型统计 {k} 为 0：条件外的翻转没有造出这种结果"
    assert st["guaranteed_frames"] >= 45 and tags_seen["out_of_range_low15_in_frame"] >= 1
    # 每组都能在 do-nothing 板上失败：组 0 有 CNT_START_REJ +1，帧组有 CNT_TX_FRAMES +1
    for g in groups:
        assert any(d[1] != 0 for d in g["deltas"]), g["id"]
    with open(os.path.join(HERE, "board_vectors_summary.json"), "w") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "board_vectors.json")))
