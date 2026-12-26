"""生成 tests/board_vectors.json（secded64 的板测向量，唯一的向量文件）。固定种子，可复现：

    cd tests && python3 gen_board_vectors.py

每组一个随机 64 位数据 d（组 id BOARD_00000 .. BOARD_49999）：
  writes: ENC_DATA <- d；DEC_DATA[0]/DEC_CHECK[0] <- 不翻转的码字；
          槽 1 <- 72 位中均匀随机翻 1 位；槽 2 <- 2,556 种组合中均匀随机翻 2 个不同位
  reads:  ENC_CHECK、DEC_OUT[k]、DEC_INFO[k]（k = 0,1,2），期望由 secded_ref 算出（64 位全字比较）
  deltas: WR_COUNT +7（每组 7 次写）
第一组另外读 ID。status = ID、WR_COUNT、SUMMARY。
脚本用寄存器级模型 RoleModel 重放全部写序列（含 3 遍）核对每个期望，并断言每组在“什么都不做”的板子上会失败。
"""

import hashlib
import json
import os
import random
import sys
from collections import Counter

import secded_ref as ref

SEED = 0x5EC64_B0A2D
NGROUPS = 50_000
RUNS = 3
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_vectors.json")


def h(v):
    return f"0x{v:016x}"


def make():
    rng = random.Random(SEED)
    groups = []
    stats = Counter()
    single_pos = Counter()
    pair_pos = Counter()
    for g in range(NGROUPS):
        d = rng.getrandbits(64)
        cw0 = ref.codeword(d)
        b1 = rng.randrange(72)
        cw1 = cw0 ^ (1 << b1)
        p = rng.sample(range(72), 2)          # 无序对上均匀
        cw2 = cw0 ^ (1 << p[0]) ^ (1 << p[1])
        single_pos[b1] += 1
        pair_pos[tuple(sorted(p))] += 1
        cws = [cw0, cw1, cw2]
        writes = [[ref.A_ENC_DATA, d]]
        for k, cw in enumerate(cws):
            writes.append([ref.a_dec_data(k), cw & ref.MASK64])
            writes.append([ref.a_dec_check(k), cw >> 64])
        reads = [[ref.A_ENC_CHECK, ref.check(d)]]
        for k, cw in enumerate(cws):
            o, pos, st = ref.decode(cw)
            assert st == k, f"组 {g} 槽 {k}: status {st}"
            reads.append([ref.a_dec_out(k), o])
            reads.append([ref.a_dec_info(k), pos | (st << 8)])
        if g == 0:
            reads.insert(0, [ref.A_ID, ref.ID_VALUE])
        stats["single_on_check"] += b1 >= 64
        groups.append({"id": f"BOARD_{g:05d}", "d": d, "writes": writes, "reads": reads,
                       "b1": b1, "p": tuple(sorted(p))})
    return groups, single_pos, pair_pos


def verify(groups):
    """用寄存器级模型按板子的执行顺序（组按文件顺序，整表重复 RUNS 遍，不复位）重放，核对期望；
    并检查每组在三种假板上都会失败：全 0、全 1、寄存器不变且计数不动。"""
    m = ref.RoleModel()
    n_acc = 0
    for run in range(RUNS):
        for g in groups:
            before = m.wr_count
            for a, v in g["writes"]:
                m.write(a, v)
                n_acc += 1
            for a, v in g["reads"]:
                assert m.read(a) == v, f"{g['id']}: 读 {a} 期望 {v:#x}，模型 {m.read(a):#x}"
                n_acc += 1
            assert (m.wr_count - before) % (1 << 64) == 7
            # 假板：每组的 WR_COUNT 增量 7 在全 0、全 1、不动的板子上都读成 0；另外 DEC_OUT[0] = d 非 0、非全 1
            vals = [v for _, v in g["reads"]]
            assert any(v != 0 for v in vals) and any(v != ref.MASK64 for v in vals)
    return n_acc


def main():
    groups, single_pos, pair_pos = make()
    n_acc = verify(groups)
    doc = {
        "runs": RUNS,
        "status": {"ID": ref.A_ID, "WR_COUNT": ref.A_WR_COUNT, "SUMMARY": ref.A_SUMMARY},
        "groups": [
            {"id": g["id"],
             "writes": [[a, h(v)] for a, v in g["writes"]],
             "reads": [[a, h(v)] for a, v in g["reads"]],
             "deltas": [[ref.A_WR_COUNT, 7]]}
            for g in groups
        ],
    }
    # 一组一行，便于 diff
    lines = ['{"runs": %d,' % RUNS,
             ' "status": %s,' % json.dumps(doc["status"]),
             ' "groups": [']
    body = [json.dumps(g, separators=(",", ":")) for g in doc["groups"]]
    lines.append(",\n".join(body))
    lines.append(']}')
    text = "\n".join(lines) + "\n"
    assert json.loads(text) == doc
    with open(OUT, "w") as f:
        f.write(text)
    sha = hashlib.sha256(text.encode()).hexdigest()
    ids = [g["id"] for g in doc["groups"]]
    assert len(set(ids)) == len(ids) == NGROUPS
    print(f"groups={NGROUPS} runs={RUNS} bytes={len(text)} sha256={sha}")
    print(f"每遍写 {NGROUPS * 7}，读 {sum(len(g['reads']) for g in groups)}（模型重放 {n_acc} 次访问，3 遍）")
    print(f"单比特位置：72 个都出现 {len(single_pos) == 72}，最少 {min(single_pos.values())} 最多 {max(single_pos.values())}"
          f"（均值 {NGROUPS / 72:.1f}），其中校验位 64..71 共 {sum(single_pos[b] for b in range(64, 72))}")
    print(f"双比特组合：出现 {len(pair_pos)} / 2556 种，最多 {max(pair_pos.values())}（均值 {NGROUPS / 2556:.1f}）")


if __name__ == "__main__":
    sys.exit(main())
