"""生成板测向量 tests/board_vectors.json（spec §6；BOARD / BOARD_SIZE / REPLAY 三者用这同一个文件）。

运行（工作区根目录）：python3 tests/gen_board_vectors.py [输出路径，默认 tests/board_vectors.json]
固定种子，输出逐字节可复现；期望密文全部由 Python cryptography 库（aes_ref.aes128）计算，FIPS 两组另与标准文本对照。

组成（每块一组，共 5,002 组）：
  fips_b, fips_c1：FIPS-197 附录 B、C.1（写密钥）
  rk<kkkk>_<j>：1,000 个随机密钥 × 每个连续 4 个随机明文块（j=0 写密钥，j=1..3 不写）
  same_<nnnn>：一个随机密钥连续 1,000 块（第 0 组写密钥，其余不写）
每组：writes [KEY0, KEY1]（需要时）、PT0、PT1；reads STATUS=0x1（DONE=1, BUSY=0）、CT0、CT1，写密钥的组再读
KEY0、KEY1 期望 0（KEY_WO 在板上的样子）；第 1 组另读 ID；deltas BLOCKS +1、DROPPED +0。每个寄存器每组只读一次。
status：{"STATUS": 1, "BLOCKS": 8, "DROPPED": 9}。

自检（断言）：每组读到的 CT0 和 CT1 都既不是 0、也不是全 1、也不等于上一组（含上一遍最后一组和上电复位值 0）
读到的同一寄存器——于是全 0、全 1、什么都不变的板子在每一组都失败；组号唯一；每组每个寄存器在 reads 中只出现一次。
"""
import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aes_ref import FIPS, M64, aes128, split  # noqa: E402

SEED = 20261225
RUNS = 3
ID_VALUE = 0x4145533132380001
A_ID, A_STATUS, A_KEY0, A_KEY1, A_PT0, A_PT1, A_CT0, A_CT1, A_BLOCKS, A_DROPPED = range(10)


def h(v):
    return f"0x{v:016x}"


def group(gid, key, pt, write_key, extra_reads=()):
    ct = aes128(key, pt)
    k0, k1 = split(key)
    p0, p1 = split(pt)
    c0, c1 = split(ct)
    writes = ([[A_KEY0, h(k0)], [A_KEY1, h(k1)]] if write_key else []) + [[A_PT0, h(p0)], [A_PT1, h(p1)]]
    reads = [[A_STATUS, h(0x1)], [A_CT0, h(c0)], [A_CT1, h(c1)]]
    if write_key:
        reads += [[A_KEY0, h(0)], [A_KEY1, h(0)]]
    reads += [list(r) for r in extra_reads]
    g = {"id": gid, "writes": writes, "reads": reads, "deltas": [[A_BLOCKS, 1], [A_DROPPED, 0]]}
    return g, (c0, c1)


def build():
    rng = random.Random(SEED)
    groups, cts = [], []
    std = {name: (k, p, c) for name, k, p, c in FIPS}
    for name, gid in (("B", "fips_b"), ("C.1", "fips_c1")):
        k, p, c = std[name]
        extra = [[A_ID, h(ID_VALUE)]] if not groups else []
        g, ct = group(gid, k, p, True, extra)
        assert (ct[0] << 64 | ct[1]) == c, f"{gid}：cryptography 与 FIPS-197 文本不符"
        groups.append(g)
        cts.append(ct)
    for kk in range(1000):
        key = rng.getrandbits(128)
        for j in range(4):
            g, ct = group(f"rk{kk:04d}_{j}", key, rng.getrandbits(128), j == 0)
            groups.append(g)
            cts.append(ct)
    key = rng.getrandbits(128)
    for n in range(1000):
        g, ct = group(f"same_{n:04d}", key, rng.getrandbits(128), n == 0)
        groups.append(g)
        cts.append(ct)
    return {"runs": RUNS, "groups": groups, "status": {"STATUS": A_STATUS, "BLOCKS": A_BLOCKS, "DROPPED": A_DROPPED}}, cts


def selfcheck(doc, cts):
    groups = doc["groups"]
    assert len(groups) == 5002, len(groups)
    assert len({g["id"] for g in groups}) == len(groups), "组号重复"
    for g in groups:
        idx = [r[0] for r in g["reads"]]
        assert len(idx) == len(set(idx)), f"{g['id']}：同一寄存器在 reads 里出现两次"
        assert not set(idx) & {r[0] for r in g["deltas"]}, f"{g['id']}：deltas 与 reads 重复读同一寄存器"
    # 能失败：每组的 CT0、CT1 都不是 0/全 1，也不等于之前最后一次读到的同一寄存器（上电为 0；多遍首尾相接）
    for run in range(RUNS):
        for i, (c0, c1) in enumerate(cts):
            prev = cts[i - 1] if i else (cts[-1] if run else (0, 0))
            for v, pv, nm in ((c0, prev[0], "CT0"), (c1, prev[1], "CT1")):
                assert v not in (0, M64), f"{groups[i]['id']}：{nm} 期望为 0 或全 1"
                assert v != pv, f"{groups[i]['id']}：{nm} 期望与上一组相同"
    n_key = sum(1 for g in groups if len(g["writes"]) == 4)
    assert n_key == 2 + 1000 + 1, n_key
    # 写序列重放：模型按写序列算出的密钥/明文与每组期望一致（每组只写 PT 的组沿用前面写的密钥）
    k0 = k1 = 0
    for g, (c0, c1) in zip(groups, cts):
        w = {a: int(v, 16) for a, v in g["writes"]}
        k0, k1 = w.get(A_KEY0, k0), w.get(A_KEY1, k1)
        ct = aes128((k0 << 64) | k1, (w[A_PT0] << 64) | w[A_PT1])
        assert split(ct) == (c0, c1), f"{g['id']}：写序列重放的密文与期望不符"


def dump(doc):
    lines = ["{", f' "runs": {doc["runs"]},', ' "status": ' + json.dumps(doc["status"]) + ",", ' "groups": [']
    gl = [json.dumps(g, separators=(",", ":")) for g in doc["groups"]]
    lines.append(",\n".join(gl))
    lines.append(" ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                            "board_vectors.json")
    doc, cts = build()
    selfcheck(doc, cts)
    text = dump(doc)
    assert json.loads(text) == doc
    with open(out, "w") as f:
        f.write(text)
    acc = sum(len(g["writes"]) + len(g["reads"]) + 2 * len(g["deltas"]) for g in doc["groups"])
    print(f"{out}: {len(doc['groups'])} 组，{RUNS} 遍；每遍访问（不含 status 读）{acc}；"
          f"sha256 {hashlib.sha256(text.encode()).hexdigest()}")


if __name__ == "__main__":
    main()
