"""compute 核对程序：用 gen_board_vectors.py 与参考模型重新生成板测向量，与静态 tests/board_vectors.json 逐字节比较，
再按 spec §3 的寄存器语义把文件独立重放 3 遍核对每个期望值。不写任何向量文件。

用法（compute）：python3 tests/check_board_vectors.py {results}
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_board_vectors as gen  # noqa: E402
import rv32_model as m  # noqa: E402


def main(results):
    t = time.perf_counter()
    m.selftest()
    vec, info = gen.build()
    text = gen.dumps(vec).encode()
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_vectors.json"), "rb") as f:
        static = f.read()
    same = text == static
    parsed = json.loads(static)
    gen.replay_check(parsed)
    groups = parsed["groups"]
    n_ill = sum(1 for g in groups if any(a == gen.ILLCNT for a, _ in g["deltas"]))
    elapsed = time.perf_counter() - t
    out = {
        "metrics": {
            "board_groups": len(groups),
            "board_instructions": sum(1 for g in groups if any(a == gen.INSTR for a, _ in g["writes"])),
            "board_illegal_groups": n_ill,
            "board_dependent_legal": info["stream"]["dependent"],
            "regenerated_identical": 1 if same else 0,
            "check_s": round(elapsed, 3),
        },
        "units": {"check_s": "s"},
        "design": {
            "what": "regenerate tests/board_vectors.json from gen_board_vectors.py (seed fixed) and the Python "
                    "reference model, compare byte for byte with the static file, then replay the static file 3 runs "
                    "under the register semantics of spec §3 and check every expected read and delta",
            "static_sha256": hashlib.sha256(static).hexdigest(),
            "regenerated_sha256": hashlib.sha256(text).hexdigest(),
            "stream": info["stream"],
            "mix": info["mix"],
        },
    }
    with open(results, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    if not same:
        print("regenerated vectors differ from tests/board_vectors.json", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
