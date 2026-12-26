"""上板向量生成器（compute 程序）：idct8x8_host 的 60,013 个向量组和 1180 / 特殊块的统计。

用法：python3 -B tests/gen_board_vectors.py {results} {job} [--check tests/board_vectors.json]
  不带 --check：制作，写 {job}/vectors.json。
  带 --check：只核对（上板用的向量是 tests/board_vectors.json 这个静态文件）：重新生成后与它逐字节比较，
  不同就以 1 退出；不写 {job}/vectors.json；metric 照报。

- 60,000 个 1180 块：(L,H) = (256,255)、(5,5)、(300,300)，每个范围正、负号各 10,000 块，每个 (L,H,符号) 集合的生成器
  都从 Rand(1) 开始（spec §7）；接着 13 个特殊块（全 0；(0,0) 或 (7,7) 单独取 -2048、-1024、-1、1、1023、2047）。
- 每块一组：writes COEF0..COEF15（每槽 16 位补码）；reads RES0..RES15 各一次，期望值是 spec §3 逐位模型的 64 位字；
  deltas [[32, 1]]（BLOCK_COUNT 正好加 1）；第一组 first 查 ID（序号 36）。status 照 spec §7。
- 统计：把上板期望输出（§3 模型）与双精度 IDCT 取整饱和到 -256..255 的结果比，按 IEEE 1180 的方法算每个集合的
  peak、pmse、omse、pme、ome，各项的六集合最大值，13 个特殊块各自的峰值误差、最大值和全 0 块输出里非零值的个数。
- 自检：组数 60,013；每组 16 写 16 读；每组都有 BLOCK_COUNT 的 delta（什么都不做的板子计数不动，必失败）；
  组 id 唯一；所有 metric 都是有限数。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time

sys.dont_write_bytecode = True

import idct_model as M  # noqa: E402
from ref_idct import LIMITS, Rand, Stats, block, reference  # noqa: E402

SETS = ((256, 255), (5, 5), (300, 300))
N_PER_SET = 10000


def hx(v: int) -> str:
    return f"0x{v:016x}"


def main(results_path: str, job_dir: str, check: str | None = None) -> int:
    t0 = time.time()
    groups = []
    metrics = {}
    stats = {}
    n_board_mismatch_vs_ref_gt1 = 0
    for lo, hi in SETS:
        for sign in (1, -1):
            sname = f"{lo}_{hi}_{'p' if sign > 0 else 'n'}"
            rand = Rand(1)
            st = Stats()
            for j in range(N_PER_SET):
                F, ref = block(rand, lo, hi, sign)
                f = M.model(F)
                st.add(f, ref)
                cw = M.coef_words(F)
                rw = M.res_words(f)
                assert M.unpack_res(rw) == f
                groups.append({"id": f"IEEE_{lo}_{hi}_{'P' if sign > 0 else 'N'}_{j:05d}",
                               "writes": [[M.COEF + i, hx(w)] for i, w in enumerate(cw)],
                               "reads": [[M.RES + i, hx(w)] for i, w in enumerate(rw)],
                               "deltas": [[M.BLOCK_COUNT, 1]]})
            r = st.result()
            stats[sname] = r
            for k, v in r.items():
                metrics[f"ieee1180_{sname}_{k}"] = float(v)
    for k in ("peak", "pmse", "omse", "pme", "ome"):
        metrics[f"ieee1180_{k}_max"] = float(max(r[k] for r in stats.values()))
    ieee_pass = all(metrics[f"ieee1180_{k}_max"] <= LIMITS[k] for k in LIMITS)

    special = {}
    zero_nonzero = None
    for name, F in M.special_blocks():
        f = M.model(F)
        ref = reference(F)
        peak = max(abs(f[y][x] - ref[y][x]) for y in range(8) for x in range(8))
        special[name] = peak
        metrics[f"special_{name}_peak"] = float(peak)
        if name == "zero":
            zero_nonzero = sum(1 for r in f for v in r if v != 0)
        groups.append({"id": f"SPECIAL_{name.upper()}",
                       "writes": [[M.COEF + i, hx(w)] for i, w in enumerate(M.coef_words(F))],
                       "reads": [[M.RES + i, hx(w)] for i, w in enumerate(M.res_words(f))],
                       "deltas": [[M.BLOCK_COUNT, 1]]})
    metrics["special_peak_max"] = float(max(special.values()))
    metrics["special_zero_nonzero"] = float(zero_nonzero)

    groups[0]["first"] = [[M.ID, hx(M.ID_VALUE)]]

    # 自检
    assert len(groups) == 60013, len(groups)
    ids = [g["id"] for g in groups]
    assert len(set(ids)) == len(ids)
    for g in groups:
        assert [a for a, _ in g["writes"]] == list(range(16))
        assert [a for a, _ in g["reads"]] == list(range(16, 32))
        assert g["deltas"] == [[32, 1]]
    for k, v in metrics.items():
        assert math.isfinite(v), k

    vec = {"runs": 3, "groups": groups, "status": {"STATUS": M.STATUS, "BLOCK_COUNT": M.BLOCK_COUNT,
                                                   "IGNORED_COUNT": M.IGNORED_COUNT}}
    data = json.dumps(vec, separators=(",", ":")).encode()
    if check is None:
        with open(os.path.join(job_dir, "vectors.json"), "wb") as fh:
            fh.write(data)
    else:
        # 只核对：重新生成的字节必须与 tests/ 里的上板向量文件完全相同；不写 {job}/vectors.json
        with open(check, "rb") as fh:
            have = fh.read()
        if have != data:
            pos = next((i for i in range(min(len(have), len(data))) if have[i] != data[i]), min(len(have), len(data)))
            print(f"{check} 与重新生成的向量不同：{len(have)} 字节对 {len(data)} 字节，第一个不同在字节 {pos}："
                  f"文件 {have[pos:pos + 60]!r}，生成 {data[pos:pos + 60]!r}", file=sys.stderr)
            return 1
    metrics["board_groups"] = float(len(groups))
    metrics["board_writes_per_run"] = float(16 * len(groups))
    metrics["board_reads_per_run"] = float(16 * len(groups))
    metrics["vectors_bytes"] = float(len(data))
    out = {
        "metrics": metrics,
        "units": {"ieee1180_peak_max": "pixel levels", "special_peak_max": "pixel levels",
                  "special_zero_nonzero": "outputs", "board_groups": "groups", "vectors_bytes": "B"},
        "design": {
            "what": "上板向量的制作和 IEEE 1180-1990 统计；不计时，没有速度指标",
            "expected_outputs": "spec/architecture.md §3 的逐位定点模型（tests/idct_model.py，纯 Python 整数运算）",
            "reference": "双精度正 DCT（像素 -> 系数取整饱和到 -2048..2047）和双精度 IDCT 取整饱和到 -256..255"
                         "（tests/ref_idct.py，拷自 ip:vulcan/ip/idct8x8/tests/ref_idct.py）",
            "generator": "IEEE 1180 的 randx = randx*1103515245 + 12345，每个 (L,H,符号) 集合从 Rand(1) 开始",
            "sets": [f"(L,H)=({lo},{hi}) sign {s:+d}: {N_PER_SET} blocks" for lo, hi in SETS for s in (1, -1)],
            "special_blocks": [n for n, _ in M.special_blocks()],
            "groups": "每块一组：16 写（COEF0..15）+ 16 读（RES0..15，期望 §3 模型的 64 位字，无 mask）+ BLOCK_COUNT delta 1；"
                      "第一组 first 查 ID",
            "ieee1180_all_within_limits": ieee_pass,
            "per_set": stats,
            "special_peak": special,
            "sha256_of_vectors": hashlib.sha256(data).hexdigest(),
            "mode": (f"只核对：重新生成的向量与 {check} 逐字节相同，没有写 {{job}}/vectors.json"
                     if check is not None else "制作：写 {job}/vectors.json"),
            "elapsed_s_self": round(time.time() - t0, 1),
        },
    }
    with open(results_path, "w") as fh:
        json.dump(out, fh)
    print(json.dumps({k: v for k, v in metrics.items() if k.endswith("_max") or k.startswith("special_zero")}))
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    chk = None
    if "--check" in args:
        i = args.index("--check")
        chk = args[i + 1]
        del args[i:i + 2]
    sys.exit(main(args[0], args[1], chk))
