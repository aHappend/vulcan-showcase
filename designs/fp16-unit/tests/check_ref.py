"""参考模型的交叉核对（经 compute 跑，不被任何 cocotb 测试模块导入）。

用法：python3 tests/check_ref.py tests/board_vectors.json {results} {out}

对测试和上板向量用到的每一个 (op, A, B)：
- 整数实现 ref_fast 的结果位 == numpy float16（float32 中算完再舍入，NaN 统一 0x7E00）；
- ref_fast 的（结果，标志）== 有理数实现 ref_frac；
- 16 条定向用例两条实现都给出合同写的（结果，标志）。
激励：EDGE（2,700 + 16），RAND_ADD/SUB/MUL（各 1,000,000，spec §7 的种子），test_power（5,000），
上板随机组（由生成器重算）。再用生成器重新生成上板向量，与 tests/board_vectors.json 逐字节比较。
"""

import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402

import fp16_ref as R  # noqa: E402
import gen_board_vectors as G  # noqa: E402


def main(vec_path, results, out):
    t0 = time.time()
    sets = {}
    R.check_directed()
    sets["edge"] = R.edge_triples() + [t[:3] for t in R.DIRECTED]
    sets["rand_add"] = [s[:3] for s in R.random_ops(0x647EC201, 1_000_000, R.ADD)]
    sets["rand_sub"] = [s[:3] for s in R.random_ops(0x647EC202, 1_000_000, R.SUB)]
    sets["rand_mul"] = [s[:3] for s in R.random_ops(0x647EC203, 1_000_000, R.MUL)]
    sets["power"] = [s[:3] for s in R.cycle_ops(0x647EC2F0, 5000)]

    os.makedirs(out, exist_ok=True)
    regen = os.path.join(out, "regen_board_vectors.json")
    n_groups = G.main(regen)                      # 生成器内部也做三方核对
    with open(regen, "rb") as fh:
        a = fh.read()
    with open(vec_path, "rb") as fh:
        b = fh.read()
    identical = a == b
    os.remove(regen)
    doc = json.loads(b)
    board = []
    for g in doc["groups"]:
        if "writes" in g:
            ab = int(g["writes"][0][1], 16)
            board.append((int(g["writes"][1][1], 16), ab & 0xFFFF, ab >> 16))
    sets["board"] = board

    metrics = {}
    total_np = total_fr = 0
    for name, tri in sets.items():
        nn, nf = R.crosscheck(tri, 1, with_numpy=True)
        metrics[f"numpy_checked_{name}"] = nn
        metrics[f"frac_checked_{name}"] = nf
        total_np += nn
        total_fr += nf
    metrics["numpy_checked"] = total_np
    metrics["frac_checked"] = total_fr
    metrics["model_mismatches"] = 0
    metrics["board_groups"] = n_groups
    metrics["board_vectors_regenerated_identical"] = 1 if identical else 0
    design = {
        "what": "参考模型 tests/fp16_ref.py 的交叉核对：整数实现 vs numpy float16（结果位，NaN 统一 0x7E00）"
                " vs fractions 有理数实现（结果和四个标志），覆盖全部仿真和上板激励",
        "numpy": np.__version__,
        "board_vectors_sha256": hashlib.sha256(b).hexdigest(),
        "seconds": round(time.time() - t0, 1),
    }
    with open(results, "w") as fh:
        json.dump({"metrics": metrics, "units": {}, "design": design}, fh, indent=1)
    print(json.dumps(metrics, indent=1))
    if not identical:
        print("重新生成的上板向量与 tests/board_vectors.json 不同")
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
