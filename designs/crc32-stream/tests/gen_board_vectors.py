#!/usr/bin/env python3
"""生成 tests/board_vectors.json（spec/architecture.md §8）。固定种子，静态文件，无 DDR 上传。

用法：python3 -B tests/gen_board_vectors.py [输出路径]（默认 tests/board_vectors.json）
每组一个随机帧：写 START（任意值）、按序写 DATA 字；帧长不是 8 的倍数时，紧接在最后一个 DATA 之前
（中间没有其他写）写 LAST_BYTES=len%8；最后用 reads 读 CRC(3) 与 COUNT(4)，期望 zlib.crc32(帧) 与 len。
生成器自己断言 §8 的每一条，审查可从本文件重算。
"""
import json
import random
import sys
import zlib

SEED = 0x5E7FC8
N_FRAMES = 100
BOUNDARY = [1, 7, 8, 9, 4095, 4096]
MIN_PER_TAIL = 10
START, DATA, LAST_BYTES, CRC, COUNT = 0, 1, 2, 3, 4
M64 = (1 << 64) - 1


def pick_lengths(rng):
    lengths = list(BOUNDARY)
    for c in range(8):
        cls = [L for L in range(1, 4097) if L % 8 == c]
        while sum(1 for L in lengths if L % 8 == c) < MIN_PER_TAIL:
            lengths.append(rng.choice(cls))  # 该类中均匀
    while len(lengths) < N_FRAMES:
        lengths.append(rng.randint(1, 4096))  # 1..4096 均匀
    rng.shuffle(lengths)
    return lengths


def adjacent_ok(lengths, crcs):
    # 上电复位态 (0, 0) 接第 1 组；第 k 组接 k+1 组；末组接下一遍首组
    seq = [(0, 0)] + list(zip(crcs, lengths))
    for a, b in zip(seq, seq[1:]):
        if a[0] == b[0] or a[1] == b[1]:
            return False
    last, first = seq[-1], seq[1]
    return last[0] != first[0] and last[1] != first[1]


def make_group(i, data, rng):
    L = len(data)
    writes = [[START, f"{rng.getrandbits(64):#x}"]]
    for off in range(0, L, 8):
        chunk = data[off:off + 8]
        if len(chunk) < 8:
            garbage = bytes(rng.randint(1, 255) for _ in range(8 - len(chunk)))  # 非零垃圾
            writes.append([LAST_BYTES, f"{len(chunk):#x}"])
            word = int.from_bytes(chunk + garbage, "little")
        else:
            word = int.from_bytes(chunk, "little")
        writes.append([DATA, f"{word:#x}"])
    crc = zlib.crc32(data)
    return {"id": f"frame_{i:03d}_len_{L}", "writes": writes,
            "reads": [[CRC, f"{crc:#x}"], [COUNT, f"{L:#x}"]]}, crc


def check_group(g, data):
    """独立复核一组：按 §2 解释写序列，得到的字节、CRC、COUNT 与帧一致。"""
    w = g["writes"]
    assert w[0][0] == START, g["id"]
    p, absorbed = 8, bytearray()
    for k, (a, v) in enumerate(w[1:], start=1):
        v = int(v, 16)
        assert 0 <= v <= M64
        if a == LAST_BYTES:
            assert 1 <= v <= 7 and k + 1 == len(w) - 1 and w[k + 1][0] == DATA, (g["id"], "LB placement")
            p = v
        else:
            assert a == DATA, g["id"]
            b = v.to_bytes(8, "little")
            if p < 8:
                assert all(x != 0 for x in b[p:]), (g["id"], "garbage must be nonzero")
            absorbed += b[:p]
            p = 8
    assert bytes(absorbed) == data, g["id"]
    if len(data) % 8:
        assert w[-2] == [LAST_BYTES, f"{len(data) % 8:#x}"], g["id"]
    else:
        assert all(a == DATA for a, _ in w[1:]), g["id"]
    assert g["reads"] == [[CRC, f"{zlib.crc32(data):#x}"], [COUNT, f"{len(data):#x}"]], g["id"]


def main(out):
    rng = random.Random(SEED)
    for attempt in range(1000):
        lengths = pick_lengths(rng)
        frames = [rng.randbytes(L) for L in lengths]
        crcs = [zlib.crc32(f) for f in frames]
        if adjacent_ok(lengths, crcs) and all(c not in (0, 0xFFFFFFFF) for c in crcs):
            break
    else:
        raise SystemExit("no arrangement satisfies the adjacency rule")
    groups = []
    for i, data in enumerate(frames):
        g, _ = make_group(i, data, rng)
        check_group(g, data)
        groups.append(g)
    vec = {"runs": 3, "groups": groups, "status": {"CRC": CRC, "COUNT": COUNT}}

    # §8 的断言
    assert len(groups) >= 100 and len(groups) == N_FRAMES
    assert all(1 <= L <= 4096 for L in lengths)
    tails = [sum(1 for L in lengths if L % 8 == c) for c in range(8)]
    assert min(tails) >= MIN_PER_TAIL, tails
    assert all(b in lengths for b in BOUNDARY)
    assert adjacent_ok(lengths, crcs)
    assert len({g["id"] for g in groups}) == len(groups)
    assert vec["runs"] == 3 and vec["status"] == {"CRC": 3, "COUNT": 4}
    writes = sum(len(g["writes"]) for g in groups)
    reads = sum(len(g["reads"]) for g in groups)
    with open(out, "w") as fh:
        json.dump(vec, fh, indent=0, separators=(",", ":"))
        fh.write("\n")
    print(f"seed {SEED:#x}: {len(groups)} frame groups, 0 diagnostic; tails {tails}; "
          f"lengths min {min(lengths)} max {max(lengths)}; bytes {sum(lengths)}; "
          f"per run {writes} writes + {reads} reads (+{2 * len(groups)} status reads); attempt {attempt}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tests/board_vectors.json")
