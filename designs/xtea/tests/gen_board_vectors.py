"""生成板测向量 tests/board_vectors.json（spec/architecture.md 6.2），固定种子。

用法（工作区根目录）：python3 tests/gen_board_vectors.py [输出路径，默认 tests/board_vectors.json]

40,020 组，每组一次运算：
  20,000 对随机密钥/明文，每对一组加密（BOARD_RND_nnnnn_ENC，期望密文）、紧跟一组解密（..._DEC，同一密钥，DATA_IN=该密文，期望原明文）；
  10 组公开向量 × 加密、解密（BOARD_KAT_nn_ENC / _DEC），每组单独插在两对随机组之间（第 500、1500、…、19500 对之后）。
每组：writes [0,KEY_HI] [1,KEY_LO] [2,DATA_IN] [3,CTRL(加密 0x1 / 解密 0x3)]；
      reads  [2,DATA_IN] [0,KEY_HI] [4,"0x2"] [5,期望]，64 位全比较、无掩码，每个索引每组只读一次。
"runs": 3，"status": {"STATUS": 4}。
生成器断言：期望值来自参考模型（公开向量组另与 kat.json 核对）；随机组期望不为全 0/全 1；
整份文件按值断言相邻两组 RESULT 期望不同（含第 1 组对复位值 0、末组对第 1 组）。
check_vectors() 供 tests/test_xtea.py 的 test_vectors_provenance 复用：从每组写入重算期望并核对整份文件。
"""
import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xtea_ref as ref  # noqa: E402  （import 时用 spec/kat.json 自检）

SEED = 0x58544541_0001
N_PAIRS = 20_000
N_GROUPS = 2 * N_PAIRS + 20
M64 = (1 << 64) - 1
KAT_SLOTS = [1000 * m + 500 for m in range(20)]   # 第 m 个公开向量组插在第 KAT_SLOTS[m] 对（0 起）之后
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_vectors.json")


def hx(v):
    return f"0x{v:016x}"


def group(gid, kh, kl, d, mode, exp):
    return {
        "id": gid,
        "writes": [[0, hx(kh)], [1, hx(kl)], [2, hx(d)], [3, "0x1" if mode == 0 else "0x3"]],
        "reads": [[2, hx(d)], [0, hx(kh)], [4, "0x2"], [5, hx(exp)]],
    }


def make():
    rng = random.Random(SEED)
    pairs = []
    while len(pairs) < N_PAIRS:
        kh, kl, p = rng.getrandbits(64), rng.getrandbits(64), rng.getrandbits(64)
        c = ref.encrypt(kh, kl, p)
        if c in (0, M64) or p in (0, M64):
            continue  # 随机组期望不为全 0/全 1：换一对
        assert ref.decrypt(kh, kl, c) == p
        pairs.append((kh, kl, p, c))
    kat_groups = []
    for v in ref.KAT:
        n = v["id"]
        kat_groups.append(group(f"BOARD_KAT_{n:02d}_ENC", v["key_hi"], v["key_lo"], v["plain"], 0, v["cipher"]))
        kat_groups.append(group(f"BOARD_KAT_{n:02d}_DEC", v["key_hi"], v["key_lo"], v["cipher"], 1, v["plain"]))
    groups = []
    slot = {s: g for s, g in zip(KAT_SLOTS, kat_groups)}
    for i, (kh, kl, p, c) in enumerate(pairs):
        groups.append(group(f"BOARD_RND_{i:05d}_ENC", kh, kl, p, 0, c))
        groups.append(group(f"BOARD_RND_{i:05d}_DEC", kh, kl, c, 1, p))
        if i in slot:
            groups.append(slot[i])
    return {"runs": 3, "status": {"STATUS": 4}, "groups": groups}


def check_vectors(doc):
    """核对整份向量文件；返回 (每组 (id, kh, kl, d, mode, exp) 列表, 摘要)。任何一条不符即 AssertionError。"""
    assert set(doc) == {"runs", "status", "groups"}, f"顶层键应为 runs/status/groups，得 {sorted(doc)}"
    assert doc["runs"] == 3, f"runs 应为 3，得 {doc['runs']}"
    assert doc["status"] == {"STATUS": 4}, f"status 应为 {{'STATUS': 4}}，得 {doc['status']}"
    gs = doc["groups"]
    assert len(gs) == N_GROUPS, f"应有 {N_GROUPS} 组，得 {len(gs)}"
    ids = [g.get("id") for g in gs]
    assert len(set(ids)) == len(ids), "组 id 有重复"
    rows = []
    kat_by_id = {v["id"]: v for v in ref.KAT}
    n_rnd_enc = n_rnd_dec = 0
    kat_seen = set()
    for i, g in enumerate(gs):
        gid = g["id"]
        assert set(g) == {"id", "writes", "reads"}, f"第 {i} 组 {gid}：键应为 id/writes/reads，得 {sorted(g)}"
        w, r = g["writes"], g["reads"]
        assert len(w) == 4 and [x[0] for x in w] == [0, 1, 2, 3], f"第 {i} 组 {gid}：writes 索引应依次为 0,1,2,3，得 {w}"
        assert all(len(x) == 2 for x in w), f"第 {i} 组 {gid}：writes 每项应为 [索引, 值]"
        kh, kl, d, ctrl = (int(x[1], 16) for x in w)
        assert w[3][1] in ("0x1", "0x3"), f"第 {i} 组 {gid}：CTRL 应为 0x1 或 0x3，得 {w[3][1]}"
        mode = 1 if ctrl == 0x3 else 0
        assert len(r) == 4 and [x[0] for x in r] == [2, 0, 4, 5], f"第 {i} 组 {gid}：reads 索引应依次为 2,0,4,5，得 {r}"
        assert all(len(x) == 2 for x in r), f"第 {i} 组 {gid}：reads 每项应为 [索引, 期望]（无掩码）"
        assert int(r[0][1], 16) == d, f"第 {i} 组 {gid}：读 DATA_IN 的期望 {r[0][1]} 不是本组写入的 {hx(d)}"
        assert int(r[1][1], 16) == kh, f"第 {i} 组 {gid}：读 KEY_HI 的期望 {r[1][1]} 不是本组写入的 {hx(kh)}"
        assert r[2][1] == "0x2", f"第 {i} 组 {gid}：读 STATUS 的期望应为 0x2，得 {r[2][1]}"
        exp = int(r[3][1], 16)
        want = ref.xtea(kh, kl, d, mode)
        assert exp == want, f"第 {i} 组 {gid}：RESULT 期望 {hx(exp)}，参考模型重算为 {hx(want)}"
        parts = gid.split("_")
        assert parts[0] == "BOARD" and parts[-1] == ("DEC" if mode else "ENC"), f"第 {i} 组 {gid}：id 与 CTRL={w[3][1]} 不符"
        if parts[1] == "RND":
            assert exp not in (0, M64), f"第 {i} 组 {gid}：随机组期望为全 0 或全 1（{hx(exp)}）"
            if mode == 0:
                n_rnd_enc += 1
            else:
                n_rnd_dec += 1
                pk = rows[-1]
                assert pk[0] == gid[:-3] + "ENC", f"第 {i} 组 {gid}：前一组应为同一对的加密组，得 {pk[0]}"
                assert (kh, kl) == (pk[1], pk[2]), f"第 {i} 组 {gid}：解密组密钥与加密组不同"
                assert d == pk[5] and exp == pk[3], f"第 {i} 组 {gid}：解密组应解该对的密文并读回原明文"
        else:
            assert parts[1] == "KAT", f"第 {i} 组 {gid}：未知类别"
            v = kat_by_id[int(parts[2])]
            assert (kh, kl) == (v["key_hi"], v["key_lo"]), f"第 {i} 组 {gid}：密钥与 kat.json 不同"
            if mode == 0:
                assert (d, exp) == (v["plain"], v["cipher"]), f"第 {i} 组 {gid}：明文/密文与 kat.json 不同"
            else:
                assert (d, exp) == (v["cipher"], v["plain"]), f"第 {i} 组 {gid}：密文/明文与 kat.json 不同"
            kat_seen.add((v["id"], mode))
        rows.append((gid, kh, kl, d, mode, exp))
    assert n_rnd_enc == N_PAIRS and n_rnd_dec == N_PAIRS, f"随机组：加密 {n_rnd_enc}、解密 {n_rnd_dec}，各应为 {N_PAIRS}"
    assert kat_seen == {(n, m) for n in range(1, 11) for m in (0, 1)}, "公开向量 10 组 × 加密/解密 不全"
    # 相邻规则（按值）：每对相邻组 RESULT 期望不同；第 1 组对复位值 0；末组对第 1 组（runs 首尾相接）
    exps = [x[5] for x in rows]
    assert exps[0] != 0, "第 1 组 RESULT 期望等于复位值 0"
    for i in range(1, len(exps)):
        assert exps[i] != exps[i - 1], f"第 {i - 1}、{i} 组（{rows[i-1][0]}、{rows[i][0]}）RESULT 期望相同 {hx(exps[i])}"
    assert exps[-1] != exps[0], "末组与第 1 组 RESULT 期望相同（runs 首尾相接）"
    summary = {"groups": len(rows), "rnd_enc": n_rnd_enc, "rnd_dec": n_rnd_dec, "kat": len(kat_seen)}
    return rows, summary


def dump(doc, path):
    # 每组一行，便于 diff
    lines = ['{"runs": 3, "status": {"STATUS": 4}, "groups": [']
    gs = doc["groups"]
    for i, g in enumerate(gs):
        lines.append(json.dumps(g, separators=(",", ":")) + ("," if i + 1 < len(gs) else ""))
    lines.append("]}")
    data = ("\n".join(lines) + "\n").encode()
    with open(path, "wb") as f:
        f.write(data)
    return hashlib.sha256(data).hexdigest()


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_OUT
    doc = make()
    check_vectors(doc)
    sha = dump(doc, out)
    with open(out) as f:
        _, summary = check_vectors(json.load(f))   # 写出的文件本身再核对一遍
    print(f"wrote {out}: {summary}, sha256 {sha}")


if __name__ == "__main__":
    main()
