"""生成 pwm_bank 的板测向量（tests/board_vectors.json）及其覆盖统计（tests/board_vectors_stats.json）。

用法：python3 tests/gen_board_vectors.py            全量（写 tests/board_vectors.json）
      python3 tests/gen_board_vectors.py --draft    草稿（写 tests/lab/draft_vectors.json）

每组（spec §7）：（可选 CLEAR）→ 8 通道 PERIOD、DUTY → ENABLE → RUN=N；poll BUSY 到 0（most_reads=N+64）；
reads 精确比较 8 通道 COUNT、HIGH_CYCLES、WRAPS，再读回 PERIOD、DUTY、ENABLE 和 RUN（=0）。
期望值来自 tests/pwm_model.py（按合同与 spec 独立写的参考模型）；N ≤ 3000 的组再用逐拍定义复算一遍。
覆盖要求由本程序统计并断言（不满足就退出，不写文件）。
"""
import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pwm_model import (PwmModel, selfcheck, step_one, M32, NCH, RUN, BUSY, CLEAR, ENABLE, ch_reg,  # noqa: E402
                       OFF_PERIOD, OFF_DUTY, OFF_COUNT, OFF_HIGH, OFF_WRAPS)

SEED = 20261226
RUNS = 3


def hx(v):
    return f"0x{v:x}"


def pick_n(rnd, g, plan):
    if g in plan["n"]:
        return plan["n"][g]
    # 对数均匀，1 .. 299,999
    return max(1, min(299999, int(math.exp(rnd.uniform(0.0, math.log(300000))))))


def pick_period(rnd, n):
    r = rnd.random()
    if r < 0.06:
        return 0
    if r < 0.12:
        return 1
    if r < 0.16:
        return rnd.randint(2, M32)
    if r < 0.24:
        return rnd.randint(2, 20)
    return rnd.randint(2, max(2, int(n * rnd.uniform(0.01, 1.2))))


def pick_duty(rnd, p):
    return rnd.choice([0, p, (p + rnd.randint(1, 1000)) & M32, rnd.randint(0, max(p, 1)),
                       rnd.randint(0, max(p, 1)), M32, (p - 1) & M32, 1, p // 2])


def make_plan(groups, draft):
    rnd = random.Random(SEED + 1)
    plan = {"n": {}}
    if draft:
        # 草稿：N=1、2、1000、50000、500000、再一组不清零
        for g, n in enumerate([1, 2, 1000, 50000, 500000, 777]):
            plan["n"][g] = n
        return plan
    big = sorted(rnd.sample(range(10, groups), 26))
    for k, g in enumerate(big):
        plan["n"][g] = 500000 if k == 7 else rnd.randint(300000, 500000)
    for g in (1, 57, 333, 640, 901):
        if g < groups and g not in plan["n"]:
            plan["n"][g] = 1
    for g in (2, 58, 334, 641, 902):
        if g < groups and g not in plan["n"]:
            plan["n"][g] = 2
    return plan


def build(groups, draft):
    rnd = random.Random(SEED)
    plan = make_plan(groups, draft)
    m = PwmModel()
    out = []
    stats = {
        "groups": 0, "sum_n": 0, "max_n": 0, "n1": 0, "n2": 0, "n_ge_300k": 0, "no_clear": 0,
        "groups_with_roles": 0, "period0_enabled": 0, "duty_eq_period": 0, "duty_gt_period": 0,
        "disabled_channel": 0, "count_gt_new_pm1": 0, "count_gt_new_pm1_p_ge2": 0,
        "enabled_channels": 0, "enabled_p_le_n": 0, "wraps_advanced_p_ge2": 0,
        "run_hi_garbage": 0, "enable_hi_garbage": 0, "stepwise_checked": 0, "accesses_per_run": 0,
    }
    for g in range(groups):
        n = pick_n(rnd, g, plan)
        clear = (g == 0) or (rnd.random() < 0.45)
        if draft and g == 5:
            clear = False
        if clear:
            m.write(CLEAR, rnd.randint(0, (1 << 64) - 1))
        prevC = list(m.C)
        prevR = list(m.R)
        # 三个不同的使能通道：DUTY=0（PERIOD≠1）、PERIOD≥2 且 DUTY≥PERIOD、PERIOD=1
        a, bb, c = rnd.sample(range(NCH), 3)
        P = [0] * NCH
        D = [0] * NCH
        en = 0
        gt_target = None
        if not clear and rnd.random() < 0.3:
            cands = [i for i in range(NCH) if i not in (a, bb, c) and prevC[i] >= 2]
            if cands:
                gt_target = rnd.choice(cands)
        for i in range(NCH):
            if i == a:
                P[i] = 0 if rnd.random() < 0.1 else rnd.randint(2, max(2, int(n * rnd.uniform(0.05, 1.2))))
                D[i] = 0
                en |= 1 << i
            elif i == bb:
                P[i] = rnd.randint(2, max(2, int(n * rnd.uniform(0.05, 1.2))))
                D[i] = rnd.choice([P[i], P[i] + rnd.randint(1, 1000), M32, 2 * P[i]]) & M32
                if D[i] < P[i]:
                    D[i] = P[i]
                en |= 1 << i
            elif i == c:
                P[i] = 1
                D[i] = rnd.choice([0, 1, rnd.randint(0, M32)])
                en |= 1 << i
            elif i == gt_target:
                P[i] = rnd.randint(2, prevC[i])  # COUNT > 新 PERIOD−1
                D[i] = pick_duty(rnd, P[i])
                en |= 1 << i
            else:
                P[i] = pick_period(rnd, n)
                D[i] = pick_duty(rnd, P[i])
                if rnd.random() < 0.75:
                    en |= 1 << i
        if draft and g == 3:
            en &= ~(1 << [i for i in range(NCH) if i not in (a, bb, c)][0])
        writes = []
        if clear:
            writes.append([CLEAR, hx(rnd.randint(0, (1 << 64) - 1))])
        for i in range(NCH):
            hp = rnd.randint(0, M32) if rnd.random() < 0.1 else 0
            hd = rnd.randint(0, M32) if rnd.random() < 0.1 else 0
            writes.append([ch_reg(i, OFF_PERIOD), hx((hp << 32) | P[i])])
            writes.append([ch_reg(i, OFF_DUTY), hx((hd << 32) | D[i])])
            m.write(ch_reg(i, OFF_PERIOD), (hp << 32) | P[i])
            m.write(ch_reg(i, OFF_DUTY), (hd << 32) | D[i])
        enw = en
        if rnd.random() < 0.2:
            enw |= rnd.randint(1, 0xFFFFFF) << 8
            stats["enable_hi_garbage"] += 1
        if rnd.random() < 0.1:
            enw |= rnd.randint(1, M32) << 32
        writes.append([ENABLE, hx(enw)])
        m.write(ENABLE, enw)
        hi = 0
        if rnd.random() < 0.3:
            hi = rnd.randint(1, M32)
            stats["run_hi_garbage"] += 1
        writes.append([RUN, hx((hi << 32) | n)])

        # 统计（运行前的状态）
        stats["groups"] += 1
        stats["sum_n"] += n
        stats["max_n"] = max(stats["max_n"], n)
        stats["n1"] += n == 1
        stats["n2"] += n == 2
        stats["n_ge_300k"] += n >= 300000
        stats["no_clear"] += not clear
        roles = (D[a] == 0 and P[a] != 1 and (en >> a) & 1 and P[bb] >= 2 and D[bb] >= P[bb] and (en >> bb) & 1
                 and P[c] == 1 and (en >> c) & 1 and len({a, bb, c}) == 3)
        stats["groups_with_roles"] += bool(roles)
        flags = {"p0": 0, "eq": 0, "gt": 0, "dis": 0, "cgt": 0, "cgt2": 0}
        for i in range(NCH):
            on = (en >> i) & 1
            if not on:
                flags["dis"] = 1
                continue
            stats["enabled_channels"] += 1
            if P[i] != 0 and P[i] <= n:
                stats["enabled_p_le_n"] += 1
            if P[i] == 0:
                flags["p0"] = 1
            if P[i] >= 2 and D[i] == P[i]:
                flags["eq"] = 1
            if P[i] >= 2 and D[i] > P[i]:
                flags["gt"] = 1
            if m.C[i] > ((P[i] - 1) & M32):
                flags["cgt"] = 1
                if P[i] >= 2:
                    flags["cgt2"] = 1
        stats["period0_enabled"] += flags["p0"]
        stats["duty_eq_period"] += flags["eq"]
        stats["duty_gt_period"] += flags["gt"]
        stats["disabled_channel"] += flags["dis"]
        stats["count_gt_new_pm1"] += flags["cgt"]
        stats["count_gt_new_pm1_p_ge2"] += flags["cgt2"]

        # 逐拍复算（小 N）
        step_expect = None
        if n <= 3000:
            step_expect = []
            for i in range(NCH):
                cc, hh, rr = m.C[i], m.H[i], m.R[i]
                if (en >> i) & 1:
                    for _ in range(n):
                        cc, hh, rr = step_one(cc, hh, rr, P[i], D[i])
                step_expect.append((cc, hh, rr))

        m.write(RUN, (hi << 32) | n)
        m.run_edges(n)
        assert m.rem == 0
        if step_expect is not None:
            got = [(m.C[i], m.H[i], m.R[i]) for i in range(NCH)]
            assert got == step_expect, f"group {g}: closed form {got} != stepwise {step_expect}"
            stats["stepwise_checked"] += 1
        for i in range(NCH):
            if (en >> i) & 1 and P[i] >= 2 and m.R[i] != prevR[i] and not clear:
                stats["wraps_advanced_p_ge2"] += 1
                break
            if (en >> i) & 1 and P[i] >= 2 and clear and m.R[i] > 0:
                stats["wraps_advanced_p_ge2"] += 1
                break

        reads = []
        for i in range(NCH):
            for off in (OFF_COUNT, OFF_HIGH, OFF_WRAPS):
                idx = ch_reg(i, off)
                reads.append([idx, hx(m.read(idx))])
        for i in range(NCH):
            for off in (OFF_PERIOD, OFF_DUTY):
                idx = ch_reg(i, off)
                reads.append([idx, hx(m.read(idx))])
        reads.append([ENABLE, hx(m.read(ENABLE))])
        reads.append([RUN, hx(0)])
        grp = {
            "id": f"BOARD_{g:04d}",
            "writes": writes,
            "poll": [{"register": BUSY, "expect": "0x0", "mask": "0x1", "most_reads": n + 64}],
            "reads": reads,
        }
        stats["accesses_per_run"] += len(writes) + (n + 64) + len(reads)
        out.append(grp)
    stats["enabled_p_le_n_share"] = round(stats["enabled_p_le_n"] / max(1, stats["enabled_channels"]), 3)
    return {"runs": RUNS, "groups": out, "status": {"RUN": RUN, "BUSY": BUSY}}, stats


def check(stats, draft):
    req = []
    g = stats["groups"]
    if draft:
        req = [("n1", 1), ("n2", 1), ("no_clear", 1)]
    else:
        req = [("groups", 1000), ("n1", 1), ("n2", 1), ("n_ge_300k", 20), ("period0_enabled", 20),
               ("duty_eq_period", 1), ("duty_gt_period", 1), ("disabled_channel", 100),
               ("count_gt_new_pm1", 1), ("count_gt_new_pm1_p_ge2", 30), ("no_clear", 300),
               ("run_hi_garbage", 50), ("stepwise_checked", 100)]
    bad = [(k, stats[k], v) for k, v in req if stats[k] < v]
    assert not bad, f"coverage not met: {bad}"
    assert stats["groups_with_roles"] == g, f"groups with the three roles: {stats['groups_with_roles']} of {g}"
    if not draft:
        assert stats["max_n"] == 500000, stats["max_n"]
        assert stats["sum_n"] <= 100_000_000, stats["sum_n"]
        assert stats["enabled_p_le_n_share"] >= 0.6, stats["enabled_p_le_n_share"]
        assert stats["wraps_advanced_p_ge2"] >= 0.9 * g, stats["wraps_advanced_p_ge2"]


def main():
    draft = "--draft" in sys.argv
    assert selfcheck(), "model selfcheck"
    groups = 6 if draft else 1040
    vec, stats = build(groups, draft)
    check(stats, draft)
    if draft:
        path = os.path.join(HERE, "lab", "draft_vectors.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
    else:
        path = os.path.join(HERE, "board_vectors.json")
    with open(path, "w") as f:
        json.dump(vec, f, separators=(",", ":"))
        f.write("\n")
    if not draft:
        with open(os.path.join(HERE, "board_vectors_stats.json"), "w") as f:
            json.dump(stats, f, indent=1, sort_keys=True)
            f.write("\n")
    print(path)
    print(json.dumps(stats, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
