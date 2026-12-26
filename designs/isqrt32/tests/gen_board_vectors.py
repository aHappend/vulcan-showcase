"""生成 tests/board_vectors.json（spec/architecture.md 第 7 节）。

    python3 tests/gen_board_vectors.py            # 写 tests/board_vectors.json
    python3 tests/gen_board_vectors.py --check    # 重新生成并与现有文件逐字节比较

构成（去重后）：
- 边界组：0、1、4294967295（id edge_<x>）。
- 平方附近组：4,096 个 k（0、1、65535，加 2..65534 中固定种子无放回抽取的 4,093 个），每个 k 的
  k*k-1（k>=1）、k*k、k*k+1；与边界组重复的只保留一次（id sq_k<k:05d>_m1 / _0 / _p1）。
- 随机组：50,000 个互不相同、且不在上两类里的数：25,000 个 0..2^32-1 均匀（rand_u_<n:05d>），
  25,000 个先均匀取位宽 w=1..32、再在 [2^(w-1), 2^w-1] 内均匀取（rand_w_<n:05d>）。
每组：writes [[1, x]]；poll STATUS(2) 直到 [1:0]=0b10（done=1、busy=0），最多 32 次读；
然后 reads [[2, "0x2"], [3, RESULT], [1, x]]；deltas [[4, 1], [5, 0]]。
板上主机的写是 posted 的，写之后紧跟的读可能在 17 拍之内就到达 role（[engine job]：读到 busy），
所以先轮询到 done 再读结果，这正是合同 STATUS 说的“读到完成之后读出的就是这个 x 的结果”。
第一组另读 ID(0)。组顺序用固定种子打乱，x=0 不排第一组。status：STATUS(2)、ACCEPT_CNT(4)、IGNORE_CNT(5)。
"""

import json
import math
import random
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "board_vectors.json"
ID_VALUE = 0x0069737172743332
SEED_K = 0x4B5F5351       # k 的抽样
SEED_RAND = 0x52414E44    # 随机数
SEED_SHUF = 0x53485546    # 打乱
N_K = 4096
N_RAND_EACH = 25_000
POLL_MOST = 32            # 轮询 STATUS 的最多读数（板上一次访问约 4.4 µs，计算只要 170 ns）


def result_word(x):
    r = math.isqrt(x)
    return ((x - r * r) << 32) | r


def h(v):
    return f"{v:#x}"


def build():
    groups = []  # (id, x)
    seen = set()

    def add(gid, x):
        if x in seen:
            return
        seen.add(x)
        groups.append((gid, x))

    for x in (0, 1, 0xFFFFFFFF):
        add(f"edge_{x}", x)

    rk = random.Random(SEED_K)
    ks = [0, 1, 65535] + rk.sample(range(2, 65535), N_K - 3)
    assert len(set(ks)) == N_K
    for k in sorted(ks):
        if k >= 1:
            add(f"sq_k{k:05d}_m1", k * k - 1)
        add(f"sq_k{k:05d}_0", k * k)
        add(f"sq_k{k:05d}_p1", k * k + 1)
    n_sq = len(groups) - 3

    rr = random.Random(SEED_RAND)
    nu = nw = 0
    while nu < N_RAND_EACH:
        x = rr.getrandbits(32)
        if x not in seen:
            nu += 1
            add(f"rand_u_{nu:05d}", x)
    while nw < N_RAND_EACH:
        w = rr.randint(1, 32)
        x = rr.randint(1 << (w - 1), (1 << w) - 1)
        if x not in seen:
            nw += 1
            add(f"rand_w_{nw:05d}", x)

    rs = random.Random(SEED_SHUF)
    rs.shuffle(groups)
    if groups[0][1] == 0:
        groups[0], groups[1] = groups[1], groups[0]

    # 自检
    xs = [x for _, x in groups]
    assert len(xs) == len(set(xs)), "x 有重复"
    assert len({g for g, _ in groups}) == len(groups), "组 id 有重复"
    assert all(0 <= x <= 0xFFFFFFFF for x in xs)
    assert xs[0] != 0
    for a, b in zip(xs, xs[1:] + xs[:1]):
        assert a != b
    assert n_sq == 3 * N_K - 1 - 2 - 2, n_sq  # k=0 只有 0,1（都与边界重复），k=1 的 0,1 重复
    assert len(groups) >= 62_000

    out_groups = []
    for i, (gid, x) in enumerate(groups):
        res = result_word(x)
        r = res & 0xFFFF
        rem = res >> 32
        assert r * r + rem == x and rem <= 2 * r and r <= 0xFFFF and rem <= 0x1FFFE
        reads = [[2, "0x2"], [3, h(res)], [1, h(x)]]
        if i == 0:
            reads.append([0, h(ID_VALUE)])
        out_groups.append({"id": gid, "writes": [[1, h(x)]],
                           "poll": [{"register": 2, "expect": "0x2", "mask": "0x3", "most_reads": POLL_MOST}],
                           "reads": reads, "deltas": [[4, 1], [5, 0]]})
    doc = {"runs": 3, "status": {"STATUS": 2, "ACCEPT_CNT": 4, "IGNORE_CNT": 5}, "groups": out_groups}
    stats = {"groups": len(groups), "edge": 3, "square": n_sq, "random": 2 * N_RAND_EACH}
    return json.dumps(doc, separators=(",", ":")) + "\n", stats


def main():
    text, stats = build()
    if "--check" in sys.argv:
        same = OUT.read_text() == text
        print(f"{stats}；与 {OUT.name} 逐字节相同：{same}")
        sys.exit(0 if same else 1)
    OUT.write_text(text)
    print(f"写出 {OUT}：{stats}，{len(text)} 字节")


if __name__ == "__main__":
    main()
