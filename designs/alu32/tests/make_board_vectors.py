"""compute 程序：用 tests/board_gen.py 和参考模型重新生成板测向量，确认与静态文件 tests/board_vectors.json
（tests/ 里唯一的板测向量文件，也作为 compute 的 vectors 参数给出）逐字节相同，并报 board_ops
（文件里的运算数，含全部边界运算）。不另写向量文件。

argv: python3 tests/make_board_vectors.py tests/board_vectors.json {results}
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_gen  # noqa: E402


def main():
    static_path, results_path = sys.argv[1:3]
    t0 = time.monotonic()
    data, stats = board_gen.render()
    gen_s = time.monotonic() - t0
    with open(static_path, "rb") as f:
        static = f.read()
    same = data == static
    sha_gen = hashlib.sha256(data).hexdigest()
    sha_static = hashlib.sha256(static).hexdigest()
    design = {
        "what": "regenerate the board vectors from the reference model (tests/alu_ref.py) with the deterministic "
                "generator tests/board_gen.py and compare byte for byte with tests/board_vectors.json (the board "
                "vectors, given as this run's vectors); board_ops counts the operations (groups) in that file",
        "one_group_per_op": True,
        "runs": board_gen.RUNS,
        "seed": board_gen.SEED,
        "generated_sha256": sha_gen,
        "static_sha256": sha_static,
        "identical_to_static": same,
        "generate_s": round(gen_s, 3),
        "python": sys.version.split()[0],
    }
    results = {
        "metrics": {
            "board_ops": stats["ops"],
            "board_edge_ops": stats["edge_ops"],
            "board_random_ops": stats["random_ops"],
            "board_groups": stats["groups"],
            "board_extra_reads": stats["extra_reads"],
            "board_accesses_per_run": stats["accesses_per_run"],
        },
        "units": {"board_ops": "ops", "board_edge_ops": "ops", "board_random_ops": "ops",
                  "board_groups": "groups", "board_extra_reads": "reads", "board_accesses_per_run": "accesses"},
        "design": design,
    }
    if not same:
        results["metrics"] = {}
        design["error"] = "generated vectors differ from tests/board_vectors.json"
        with open(results_path, "w") as f:
            json.dump(results, f, indent=1)
        print(f"MISMATCH: generated {sha_gen} != static {sha_static}", file=sys.stderr)
        return 1
    with open(results_path, "w") as f:
        json.dump(results, f, indent=1)
    print(json.dumps(stats), sha_gen)
    return 0


if __name__ == "__main__":
    sys.exit(main())
