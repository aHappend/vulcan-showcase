"""生成 sort8 的板测向量 tests/board_vectors.json（spec/architecture.md 第 6 节）。

用法（工作区根目录）：python3 tests/gen_board_vectors.py [输出路径]，默认写 tests/board_vectors.json。
确定的种子：同一份代码每次写出同样的字节。

每组恰好一次排序，没有其他用途的组：
  writes IN0、IN1、MODE、CTRL=0x1；
  poll   STATUS（索引 1）直到 [1:0] == 0b10（done=1、busy=0），最多 16 次读：板上的写是 posted 的，
         写 CTRL 之后紧跟的读可能只晚 10 到 14 拍就到达 role，落在 D=10 的 busy 窗口里（reviews/8-board.md），
         所以先等 done 再读结果；poll 读到的次数只记录、不比较；
  reads  STATUS（掩码 0x3，期望 0x2）、OUT0、OUT1、POS（全 64 位比较）；
  deltas COUNT（索引 6）+1。
status {"STATUS": 1, "COUNT": 6}。期望值全部来自 tests/sort8_ref.py（合同的参考模型）。

断言（任何一条不满足就不写文件）：
- 组数 >= 30,000；四种模式、每个定向类别的组数满足下面的计划，并打印；
- 每组的数据确实属于它的类别（sort8_cases.check_case）；
- 相邻两组的 OUT0、OUT1、POS 期望各自都不同，最后一组与第一组也算相邻（三遍之间不复位）；
- 第一组的 OUT0、OUT1、POS 都不等于复位值 0；
- 全相同类的值在整个文件里互不相同；
- 用 sort8_cycle.Model 按文件的访问顺序逐拍重放 3 遍，两种节拍各一次：每次访问后空 16 拍
  （board_replay 的默认间隔），以及写之后紧跟下一次访问、读之后空 16 拍（posted 写）；
  每个 poll 在 most_reads 之内满足，每个读的期望和 COUNT 的差都与模型一致。
"""

import hashlib
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from sort8_ref import (MODES, MODE_NAMES, MASK64, REG_STATUS, REG_CTRL, REG_MODE, REG_IN0, REG_IN1,  # noqa: E402
                       REG_COUNT, REG_OUT0, REG_OUT1, REG_POS, expected_regs, in_regs)
from sort8_cases import CATS, DIRECTED, make_cases, check_case, distinct_same_values  # noqa: E402
from sort8_cycle import Model  # noqa: E402

SEED = 0x50_8708_B0A2D
RUNS = 3
# 每种模式 8000 组，四种模式共 32,000 组
PER_MODE = {"random": 4800, "all_same": 200, "sorted": 500, "reversed": 500, "many_dup": 1200,
            "extremes": 250, "extremes_mixed": 150, "near_boundary": 400}
MIN_GROUPS = 30000
POLL_MOST_READS = 16  # D=10：posted 写之后紧跟的读最多早 10 拍，16 次读远够


def h64(v):
    return f"0x{v & MASK64:016x}"


def arrange(cases):
    """重排，使相邻两组（含末组接首组）的 OUT0、OUT1、POS 期望各自都不同；第一组都不为 0。"""
    exps = [expected_regs(xs, mode) for xs, mode, _ in cases]
    order = list(range(len(cases)))

    def clash(a, b):
        ea, eb = exps[a], exps[b]
        return ea[0] == eb[0] or ea[1] == eb[1] or ea[2] == eb[2]

    # 第一组：三个结果寄存器都不为复位值 0
    for k, i in enumerate(order):
        if all(v != 0 for v in exps[i]):
            order[0], order[k] = order[k], order[0]
            break
    n = len(order)
    for i in range(1, n):
        if not clash(order[i - 1], order[i]):
            continue
        for j in range(i + 1, n):
            if not clash(order[i - 1], order[j]):
                order[i], order[j] = order[j], order[i]
                break
        else:
            raise AssertionError(f"无法给第 {i} 组找到不冲突的组")
    # 末组接首组；以及上面交换可能留下的冲突，统一再修
    for _ in range(5):
        bad = [i for i in range(n) if clash(order[i - 1], order[i])]  # i=0 即末组接首组
        if not bad:
            break
        for i in bad:
            if i == 0:
                i = n - 1  # 换掉末组
            for j in range(1, n - 1):
                if j in (i - 1, i, (i + 1) % n):
                    continue
                a, b = order[i], order[j]
                ok_i = not clash(order[i - 1], b) and not clash(b, order[(i + 1) % n])
                ok_j = not clash(order[j - 1], a) and not clash(a, order[j + 1])
                if ok_i and ok_j:
                    order[i], order[j] = b, a
                    break
    return [cases[i] for i in order], [exps[i] for i in order]


def build():
    rng = random.Random(SEED)
    n_same = 4 * PER_MODE["all_same"]
    same_vals = distinct_same_values(rng, n_same)
    assert len(set(same_vals)) == n_same
    cases = make_cases(rng, PER_MODE, same_vals)
    cases, exps = arrange(cases)

    groups = []
    for k, ((xs, mode, cat), (o0, o1, p)) in enumerate(zip(cases, exps)):
        i0, i1 = in_regs(xs)
        groups.append({
            "id": f"sort_{k + 1:05d}",
            "about": f"{MODE_NAMES[mode]} {cat}",
            "writes": [[REG_IN0, h64(i0)], [REG_IN1, h64(i1)], [REG_MODE, h64(mode)], [REG_CTRL, "0x1"]],
            "poll": [{"register": REG_STATUS, "expect": "0x2", "mask": "0x3", "most_reads": POLL_MOST_READS}],
            "reads":[[REG_STATUS, "0x2", "0x3"], [REG_OUT0, h64(o0)], [REG_OUT1, h64(o1)],
                      [REG_POS, h64(p)]],
            "deltas": [[REG_COUNT, 1]],
        })
    vec = {"runs": RUNS, "groups": groups, "status": {"STATUS": REG_STATUS, "COUNT": REG_COUNT}}
    return vec, cases, exps


def verify(vec, cases, exps):
    groups = vec["groups"]
    n = len(groups)
    assert n >= MIN_GROUPS, n
    assert len({g["id"] for g in groups}) == n
    # 类别与模式计数
    tally = {}
    for xs, mode, cat in cases:
        check_case(xs, mode, cat)
        tally[(mode, cat)] = tally.get((mode, cat), 0) + 1
    print(f"组数 {n}（每组一次排序），runs {vec['runs']}")
    for mode in MODES:
        row = ", ".join(f"{c}={tally.get((mode, c), 0)}" for c in CATS)
        tot = sum(tally.get((mode, c), 0) for c in CATS)
        print(f"  模式 {MODE_NAMES[mode]:14s} 共 {tot}: {row}")
        for c in CATS:
            assert tally.get((mode, c), 0) == PER_MODE[c], (mode, c)
    for c in CATS:
        tot = sum(tally.get((m, c), 0) for m in MODES)
        print(f"  类别 {c:15s} 共 {tot}{'（定向）' if c in DIRECTED else ''}")
    same = [xs[0] for xs, _, cat in cases if cat == "all_same"]
    assert len(same) == len(set(same)), "全相同类的值有重复"
    # 相邻（含末组接首组）
    for i in range(n):
        a, b = exps[i - 1], exps[i]
        assert a[0] != b[0] and a[1] != b[1] and a[2] != b[2], f"第 {i} 组与前一组的期望读数有相同的"
    assert all(v != 0 for v in exps[0]), "第一组的期望读数等于复位值 0"
    # 期望值核对：与参考模型、与写入的输入一致
    for g, (xs, mode, cat), (o0, o1, p) in zip(groups, cases, exps):
        assert expected_regs(xs, mode) == (o0, o1, p)
        w = dict((a, int(d, 16)) for a, d in g["writes"])
        assert (w[REG_IN0], w[REG_IN1]) == in_regs(xs) and w[REG_MODE] == mode and w[REG_CTRL] == 1
    for g in groups:
        assert g["poll"] == [{"register": REG_STATUS, "expect": "0x2", "mask": "0x3",
                              "most_reads": POLL_MOST_READS}]
    # 逐拍重放：按文件的访问顺序；复位只在开始时一次。两种节拍：
    #   spaced：每次访问后空 16 拍（board_replay 默认）；
    #   posted：写之后紧跟下一次访问（0 空拍），读之后空 16 拍（板上 posted 写可能这样到达）。
    for pacing in ("spaced", "posted"):
        m = Model()
        e = 0
        poll_reads = {}

        def access(rd, wr, addr, data):
            nonlocal e
            _, val, _ = m.step(e, (1, rd, wr, addr, data, None))
            e += 1
            gap = 0 if (wr and pacing == "posted") else 16
            for _ in range(gap):  # 空拍只在排序进行中才影响状态，其余跳过
                if m.busy:
                    m.step(e, (1, 0, 0, 0, 0, None))
                e += 1
            return val

        for run in range(vec["runs"]):
            for g in groups:
                before = {a: access(1, 0, a, 0) for a, _ in g["deltas"]}
                for a, d in g["writes"]:
                    access(0, 1, a, int(d, 16))
                for p in g["poll"]:
                    mask, want = int(p["mask"], 16), int(p["expect"], 16)
                    for k in range(1, p["most_reads"] + 1):
                        if access(1, 0, p["register"], 0) & mask == want & mask:
                            break
                    else:
                        raise AssertionError(f"{pacing} 第 {run + 1} 遍 {g['id']}：poll {p['most_reads']} 次未满足")
                    poll_reads[k] = poll_reads.get(k, 0) + 1
                for r in g["reads"]:
                    got = access(1, 0, r[0], 0)
                    want = int(r[1], 16)
                    mask = int(r[2], 16) if len(r) > 2 else MASK64
                    assert got & mask == want & mask, (pacing, run, g["id"], r, hex(got))
                for a, dlt in g["deltas"]:
                    after = access(1, 0, a, 0)
                    assert (after - before[a]) & MASK64 == dlt, (pacing, run, g["id"], a)
        print(f"  逐拍重放（{pacing}）{vec['runs']} 遍：{n} 组全部与模型一致；poll 读到满足所用次数 {sorted(poll_reads.items())}")


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "board_vectors.json")
    vec, cases, exps = build()
    verify(vec, cases, exps)
    text = json.dumps(vec, separators=(",", ":")) + "\n"
    with open(out, "w") as f:
        f.write(text)
    print(f"写出 {out}：{len(text)} 字节，sha256 {hashlib.sha256(text.encode()).hexdigest()}")


if __name__ == "__main__":
    main()
