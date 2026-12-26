"""生成 tests/board_vectors.json（spec/architecture.md §7）。固定种子，静态 JSON，不经 compute。

  python3 tests/gen_board_vectors.py [输出路径]      （默认 tests/board_vectors.json）

文件里只有操作数组，每组恰好一个操作数：
  writes [[0, x]]；reads 依次读 OPERAND(0)=x、POPCNT..BSWAP(1..6)=参考模型、ID(7)=0x42495443。
  WR_COUNT 只放 status（三遍之间累加）。status {"ID": 7, "WR_COUNT": 8}，runs 3。
操作数：第一组全 1，第二组 0，然后 64 个单 1、64 个单 0，再 30,100 个随机数（1 的密度变化，见 bitcount_ref.random_operand），
全部两两不同（随机数不与边界值重复），POPCNT/CLZ/CTZ 的 0..64 每个值都出现。
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bitcount_ref as ref  # noqa: E402

SEED = 0xB0A2D_2025
N_RANDOM = 30_100


def operands():
    bnd = ref.boundary_operands()          # 0, 全 1, 单 1 ×64, 单 0 ×64
    bnd = [bnd[1], bnd[0]] + bnd[2:]       # 第一组全 1，紧接着 0
    rnd = ref.random_operands(random.Random(SEED), N_RANDOM, exclude=bnd)
    ops = bnd + rnd
    assert ops[0] == ref.M64 and ops[1] == 0
    assert len(set(ops)) == len(ops), "操作数有重复"
    ref.check_coverage(ops, "板测操作数")
    return ops, len(rnd)


def h(v):
    return f"0x{v:016x}"


def main(path):
    ref.selfcheck()
    ops, n_rnd = operands()
    groups = []
    for i, x in enumerate(ops):
        r = ref.results(x)
        reads = [[0, h(x)]] + [[k + 1, h(r[k])] for k in range(6)] + [[7, h(ref.ID_VALUE)]]
        groups.append({"id": f"BOARD_{i:05d}", "writes": [[0, h(x)]], "reads": reads})
    with open(path, "w") as f:
        f.write('{"runs": 3, "status": {"ID": 7, "WR_COUNT": 8}, "groups": [\n')
        f.write(",\n".join(json.dumps(g, separators=(",", ":")) for g in groups))
        f.write("\n]}\n")
    pc, lz, tz = ref.coverage(ops[130:])
    print(f"{path}: {len(groups)} 组（边界 130，随机 {n_rnd}），全部两两不同；"
          f"随机数单独覆盖 POPCNT {len(pc)} 个值、CLZ {len(lz)} 个、CTZ {len(tz)} 个；合起来 0..64 全覆盖")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                           "board_vectors.json"))
