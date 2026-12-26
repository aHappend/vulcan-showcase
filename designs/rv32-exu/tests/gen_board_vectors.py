"""板测向量生成器：写出静态 tests/board_vectors.json（用法：python3 gen_board_vectors.py [输出路径]）。

规则（notes/test-plan.md 的“板测”一节）：
- 每条指令一组，N_GROUPS = 50,000 组；其中 N_ILLEGAL = 2,500 组（5%）是非法字，按 rv32_model.ILLEGAL_CLASSES
  的 19 类轮流分配（打乱位置），第 1 组固定为合法指令。
- 第 1 组先写 x1..x31 全部初值，再写 INSTR；最后一组在本条指令的读之后再读 x0..x31 全部 32 个寄存器。
- 每组：写 INSTR；第一次读 STATUS 用 fields，只要求是 BUSY(0x1) 或完成值（合法 0x2、非法 0x6）之一——主机写是 posted，
  这次读可能在除法完成前到达（spec §4 的板上实测 [engine job]）；读 rd 字段那个寄存器（合法为结果，x0 为 0；非法应不变）；
  读 RESULT（合法为本条结果；非法为上一条合法指令的结果，不变）；再读一次 STATUS，精确期望完成值（spec §7）；
  deltas COUNT +1，非法另加 ILLEGAL_COUNT +1。
- 依赖与注入：rv32_model.Stream（候选表为最近 8 条合法指令的 rd，rs1/rs2 以 0.75 的概率取自候选表；
  R 型 30% 先由主机给 rs2 写新值、其余 10% 给 rs1 写新值，这些写在同一组里、写 INSTR 之前）；
  rd 3% 为 x0、5% 沿用上一条的 rd、其余在 x1..x31 均匀取；4% 的 rs1=rd，4% 的 rs2=rs1。
- 每遍开头重写全部初值，所以 3 遍读数相同；第 1 组是合法指令，RESULT 在每遍第 1 组之后都一样。
"""
import json
import random
import sys
from collections import Counter

import rv32_model as m

SEED = 0xB0A2D_2026
N_GROUPS = 50_000
N_ILLEGAL = 2_500
RUNS = 3
INSTR, STATUS, COUNT, ILLCNT, RESULT = 32, 33, 34, 35, 36


def h(v):
    return f"0x{v & m.M32:x}"


def build():
    rng = random.Random(SEED)
    # 初值：8 个边界值 + 23 个随机值，打乱放进 x1..x31
    init = [0] +rng.sample([0, 1, m.M32, 0x7FFFFFFF, 0x80000000, 2, 0xFFFFFFFE, 0x1F]
                            + [rng.getrandbits(32) for _ in range(23)], 31)
    ill_pos = sorted(rng.sample(range(1, N_GROUPS), N_ILLEGAL))
    classes = [m.ILLEGAL_CLASSES[i % len(m.ILLEGAL_CLASSES)] for i in range(N_ILLEGAL)]
    rng.shuffle(classes)
    ill_at = dict(zip(ill_pos, classes))

    regs = list(init)
    result = None
    stream = m.Stream(rng, regs)
    groups = []
    stats = Counter()
    for g in range(N_GROUPS):
        writes = []
        if g == 0:
            writes += [[i, h(init[i])] for i in range(1, 32)]
        if g in ill_at:
            w = m.rand_illegal(rng, ill_at[g])
            stats["ILLEGAL:" + ill_at[g]] += 1
        else:
            hw, w = stream.next()
            for r, v in hw:      # 主机先给一个源寄存器写新值（防止依赖链退化）
                writes.append([r, h(v)])
                regs[r] = v
            stats[m.decode(w)[0]] += 1
        legal, rd, res = m.execute(regs, w)
        writes.append([INSTR, h(w)])
        if legal:
            stream.commit(w)
            result = res
            if rd:
                regs[rd] = res
        assert result is not None  # 第 1 组是合法指令
        done = "0x2" if legal else "0x6"
        # 第一次读 STATUS 可能在指令完成前到达（主机写是 posted，spec §4 板上实测）：BUSY 或完成值都接受；
        # rd、RESULT 之后再读一次 STATUS，精确期望完成值（spec §7）。
        reads = [[STATUS, done, [{"mask": "0xffffffffffffffff", "values": ["0x1", done]}]],
                 [rd, h(regs[rd] if rd else 0)], [RESULT, h(result)], [STATUS, done]]
        if g == N_GROUPS - 1:
            reads += [[i, h(regs[i] if i else 0)] for i in range(32)]
        deltas = [[COUNT, 1]] if legal else [[COUNT, 1], [ILLCNT, 1]]
        groups.append({"id": f"BOARD_{g:05d}", "writes": writes, "reads": reads, "deltas": deltas})
    vec = {"runs": RUNS, "groups": groups,
           "status": {"STATUS": STATUS, "COUNT": COUNT, "ILLEGAL_COUNT": ILLCNT, "INSTR": INSTR, "RESULT": RESULT}}
    info = {"groups": N_GROUPS, "illegal": N_ILLEGAL, "legal": N_GROUPS - N_ILLEGAL,
            "stream": stream.stats(), "mix": dict(sorted(stats.items())),
            "distinct_final_values": len(set(regs))}
    return vec, info


def dumps(vec):
    """一组一行，字节确定。"""
    parts = ['{"runs": %d, "status": %s, "groups": [\n' % (vec["runs"], json.dumps(vec["status"]))]
    parts.append(",\n".join(json.dumps(g, separators=(",", ":")) for g in vec["groups"]))
    parts.append("\n]}\n")
    return "".join(parts)


def replay_check(vec):
    """独立于生成过程，按 spec §3 的寄存器语义把文件重放 RUNS 遍，核对每个期望值（以及 COUNT 的 delta）。"""
    regs = [0] * 32
    count = ill = result = 0
    for run in range(vec["runs"]):
        for g in vec["groups"]:
            c0, i0 = count, ill
            for a, v in g["writes"]:
                v = int(v, 16)
                if a < 32:
                    if a:
                        regs[a] = v
                elif a == INSTR:
                    legal, rd, res = m.execute(regs, v)
                    count += 1
                    if legal:
                        result = res
                        if rd:
                            regs[rd] = res
                    else:
                        ill += 1
                    st = 0x2 if legal else 0x6
                else:
                    raise AssertionError(f"{g['id']} 写了非 X/INSTR 寄存器 {a}")
            val = {STATUS: st, COUNT: count, ILLCNT: ill, RESULT: result}
            st_reads = [r for r in g["reads"] if r[0] == STATUS]
            assert len(st_reads) == 2 and len(st_reads[0]) == 3 and len(st_reads[1]) == 2, g["id"]
            assert g["reads"][-1 if len(g["reads"]) == 4 else 3] == st_reads[1], g["id"]  # 精确的 STATUS 在 rd、RESULT 之后
            for r in g["reads"]:
                a, v = r[0], r[1]
                got = (regs[a] if a else 0) if a < 32 else val[a]
                assert got == int(v, 16), (run, g["id"], a, hex(got), v)
                if len(r) == 3:   # fields：完成值与 BUSY 都必须被接受，0 与全 1 不被接受
                    (f,) = r[2]
                    vals = {int(x, 16) for x in f["values"]}
                    assert int(f["mask"], 16) == (1 << 64) - 1 and vals == {0x1, st}, (g["id"], r)
            for a, d in g["deltas"]:
                assert {COUNT: count - c0, ILLCNT: ill - i0}[a] == d, (run, g["id"], a)
            assert count - c0 == 1, g["id"]
    return True


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "board_vectors.json"
    m.selftest()
    vec, info = build()
    replay_check(vec)
    with open(out, "w") as f:
        f.write(dumps(vec))
    print(json.dumps(info, ensure_ascii=False, indent=1))
