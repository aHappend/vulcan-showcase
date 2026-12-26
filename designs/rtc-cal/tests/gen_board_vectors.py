"""生成 rtc_cal 的板测向量（经 compute 运行：python3 tests/gen_board_vectors.py {job} {results}）。

每组（spec 第 8 节）：写 CTRL=1、STATUS=3、SET_TIME、ALARM、ADV_N，再按序读 TIME（等推进结束）和 STATUS。
非法设置组：先写合法 SET_TIME（STATUS=3 已清 ERR），再写非法 SET_TIME 或非法 ALARM，再推进 N。
期望值来自 tests/rtc_model.py。随机组 rand_NNNNN（5,000 组），边界组 edge_<类别>_<序号>。
相邻两组（含最后一组与第一组，第 2、3 遍时相邻）的期望 TIME 都不同，所以“什么都不做”的板子也读不对。

上板用的是 tests/board_vectors.json：本程序（种子 20261225）在 [engine job]、[engine job]、[engine job]
三次运行中写出的同一份字节（sha256 189ef73d48b1548716bf2c9b000a464a4dc9380a3ca718a185fbebcbc13d466a），原样放进 tests/。
tests/check_board_vectors.py 用寄存器级模型独立复核它的每个期望。
"""
from __future__ import annotations

import json
import random
import sys

import rtc_model as m

N_RAND = 5000
SEED = 20261225
C, NM = m.C, m.N_MAX


def h(v: int) -> str:
    return "0x%x" % v


class Gen:
    def __init__(self):
        self.rng = random.Random(SEED)
        self.groups = []
        self.stats = {"alarm_hit_groups": 0, "err_groups": 0, "garbage_bits_groups": 0}

    def group(self, gid, start, n, alarm, illegal=None, garbage=False):
        """illegal: (寄存器, 非法字段)：在合法设置之后、推进之前写入。"""
        rng = self.rng
        assert m.valid(start) and m.valid(alarm) and 0 <= n <= NM
        wd = (rng.randrange(8), rng.randrange(32)) if garbage else (0, 0)
        upper = rng.randrange(1 << 32) if garbage else 0
        writes = [[m.R_CTRL, h(1)], [m.R_STATUS, h(3)],
                  [m.R_SET_TIME, h(m.pack(start, *wd))], [m.R_ALARM, h(m.pack(alarm, *wd))]]
        err = 0
        if illegal is not None:
            reg, bad = illegal
            assert not m.valid(bad) and reg in (m.R_SET_TIME, m.R_ALARM)
            writes.append([reg, h(m.pack(bad, *wd))])
            err = 1
        writes.append([m.R_ADV_N, h((upper << 32) | n)])
        end = m.advance(start, n)
        hit = m.alarm_hit(start, alarm, n)
        status = (m.ST_ALARM if hit else 0) | (m.ST_ERR if err else 0) | m.ST_MODE
        self.groups.append({"id": gid, "writes": writes,
                            "reads": [[m.R_TIME, h(m.pack_time(end))], [m.R_STATUS, h(status)]],
                            "_end": end, "_n": n})
        self.stats["alarm_hit_groups"] += hit
        self.stats["err_groups"] += err
        self.stats["garbage_bits_groups"] += garbage


def edges(g: Gen):
    rng = g.rng
    cats = {}

    def add(cat, start, n, alarm=None, illegal=None):
        if alarm is None:
            alarm = m.from_sec(rng.randrange(C))
        cats.setdefault(cat, []).append((start, n, alarm, illegal))

    for y in (2000, 2024, 2096, 2004):
        add("leapfeb", (y, 2, 28, 23, 59, 59), 1)
        add("leapfeb", (y, 2, 29, 23, 59, 59), 1)
    add("leapfeb", (2024, 2, 28, 12, 0, 0), 86400)
    add("leapfeb", (2024, 1, 31, 6, 0, 0), 29 * 86400)
    add("leapfeb", (2000, 2, 1, 0, 0, 0), 28 * 86400 + 3600)
    for y in (2001, 2023, 2099, 2100 - 2):
        add("commonfeb", (y, 2, 28, 23, 59, 59), 1)
    add("commonfeb", (2023, 2, 28, 12, 0, 0), 86400)
    add("commonfeb", (2023, 1, 31, 6, 0, 0), 29 * 86400)
    for y in (2023, 2024):
        for mo in (4, 6, 9, 11):
            add("month30", (y, mo, 30, 23, 59, 59), 1)
    add("month30", (2050, 4, 30, 0, 0, 0), 86400)
    for mo in (1, 3, 5, 7, 8, 10):
        add("month31", (2024, mo, 31, 23, 59, 59), 1)
    add("month31", (2099, 1, 31, 23, 59, 59), 1)
    add("month31", (2001, 7, 31, 0, 0, 0), 86400)
    for y in (2000, 2023, 2024, 2098, 2063):
        add("yearend", (y, 12, 31, 23, 59, 59), 1)
    add("yearend", (2024, 12, 31, 0, 0, 0), 86400)
    add("yearend", (2023, 1, 1, 0, 0, 0), 365 * 86400 - 1)
    last = (2099, 12, 31, 23, 59, 59)
    add("wrap", last, 1)
    add("wrap", last, 1, alarm=(2000, 1, 1, 0, 0, 0))
    add("wrap", last, 2)
    add("wrap", (2099, 12, 31, 0, 0, 0), 86400)
    add("wrap", (2099, 6, 1, 0, 0, 0), 365 * 86400)
    add("wrap", (2099, 12, 31, 23, 59, 0), 3600)
    add("wrap", (2090, 3, 3, 3, 3, 3), C - 1)
    add("wrap", last, C + 1)
    for st0 in (m.RESET_TIME, last, (2024, 2, 29, 0, 0, 0), (2061, 10, 10, 10, 10, 10)):
        add("n0", st0, 0, alarm=st0)
    add("n0", (2077, 7, 7, 7, 7, 7), 0, alarm=(2077, 7, 7, 7, 7, 8))
    for st0 in ((2000, 1, 1, 0, 0, 0), (2033, 3, 3, 3, 3, 59), (2044, 4, 4, 4, 59, 59), (2055, 5, 5, 23, 59, 59)):
        add("n1", st0, 1, alarm=m.advance(st0, 1))
    add("n1", (2066, 6, 6, 6, 6, 6), 1)
    for st0 in (m.RESET_TIME, last, (2024, 2, 29, 12, 0, 0), m.from_sec(rng.randrange(C)),
                m.from_sec(rng.randrange(C))):
        add("nmax", st0, NM)
    for n in (C, C, C + 1, C + 86400, (C + NM) // 2, NM - 1):
        st0 = m.from_sec(rng.randrange(C))
        add("ncycle", st0, n, alarm=st0 if len(cats.get("ncycle", [])) % 2 == 0 else None)
    for k in range(6):
        st0 = m.from_sec(rng.randrange(C))
        n = (100, 86400 * 40, NM, 3600, C - 2, 2 ** 31)[k]
        add("alarmpass", st0, n, alarm=m.advance(st0, rng.randrange(1, min(n, C - 1))))
    add("alarmpass", (2099, 12, 31, 23, 59, 50), 20, alarm=(2000, 1, 1, 0, 0, 3))
    for k in range(6):
        st0 = m.from_sec(rng.randrange(C))
        n = (1, 59, 86400, 2 ** 31 + 7, C - 1, 1000)[k]
        add("alarmstop", st0, n, alarm=m.advance(st0, n))
    st0 = m.from_sec(rng.randrange(C))
    add("alarmstop", st0, 500, alarm=m.advance(st0, 501))          # 差 1 秒，不命中
    st0 = m.from_sec(rng.randrange(C))
    add("alarmstop", st0, 500, alarm=st0)                          # d=0，不命中
    bad_times = [(2023, 2, 29, 0, 0, 0), (2024, 1, 1, 25, 0, 0), (2100, 1, 1, 0, 0, 0), (1999, 12, 31, 23, 59, 59),
                 (2024, 1, 1, 0, 0, 60), (2024, 1, 1, 0, 60, 0), (2024, 13, 1, 0, 0, 0), (2024, 0, 1, 0, 0, 0),
                 (2024, 1, 0, 0, 0, 0), (2024, 1, 32, 0, 0, 0), (2024, 4, 31, 0, 0, 0), (2024, 2, 30, 0, 0, 0),
                 (2024, 1, 1, 24, 0, 0)]
    for bad in bad_times:
        st0 = m.from_sec(rng.randrange(C))
        n = rng.randrange(1, 10 ** 6)
        add("illegal", st0, n, illegal=(m.R_SET_TIME, bad))
    for bad in bad_times[:7]:
        st0 = m.from_sec(rng.randrange(C))
        n = rng.randrange(10, 10 ** 6)
        # 合法闹钟在这次推进中命中；若非法闹钟被错误接受，标志就会读成 0
        add("illegal", st0, n, alarm=m.advance(st0, rng.randrange(1, n)), illegal=(m.R_ALARM, bad))
    for cat, items in cats.items():
        for i, (st0, n, al, ill) in enumerate(items):
            g.group(f"edge_{cat}_{i:02d}", st0, n, al, ill, garbage=(i % 3 == 2))
    return sorted(cats)


def random_groups(g: Gen):
    rng = g.rng
    for i in range(N_RAND):
        st0 = m.from_sec(rng.randrange(C)) if rng.random() < 0.9 else m.from_sec(C - 1 - rng.randrange(10 ** 7))
        k = rng.random()
        if k < 0.4:
            n = rng.randrange(NM + 1)
        elif k < 0.55:
            n = rng.randrange(C, NM + 1)
        else:
            n = rng.randrange(1 << rng.randrange(0, 32))
        k = rng.random()
        if k < 0.3 and n > 0:
            al = m.advance(st0, rng.randrange(1, min(n, C - 1) + 1))
        elif k < 0.45:
            al = m.advance(st0, min(n, C - 1))
        elif k < 0.55:
            al = m.advance(st0, n + 1)
        elif k < 0.6:
            al = st0
        else:
            al = m.from_sec(rng.randrange(C))
        g.group(f"rand_{i:05d}", st0, n, al, garbage=rng.random() < 0.5)


def fix_neighbours(groups):
    """保证相邻组（循环相邻）的期望 TIME 不同，且第一组不等于复位值。"""
    n = len(groups)
    for i in range(n):
        prev = groups[i - 1]["_end"] if i > 0 else None
        if prev is not None and groups[i]["_end"] == prev:
            j = i + 1
            while groups[j]["_end"] == prev:
                j += 1
            groups[i], groups[j] = groups[j], groups[i]
    assert groups[0]["_end"] != m.RESET_TIME
    for i in range(n):
        assert groups[i]["_end"] != groups[i - 1]["_end"], f"相邻组期望相同: {groups[i]['id']}"


def apply_given(path: str):
    """应用给定的向量文件（compute 的 vectors 参数）：用寄存器级模型执行各组的写，核对每个读的期望。"""
    from check_board_vectors import RegModel, num
    with open(path, "rb") as f:
        raw = f.read()
    vec = json.loads(raw)
    rm, compared, bad = RegModel(), 0, 0
    for _run in range(vec.get("runs", 1)):
        for g in vec["groups"]:
            for a, v in g["writes"]:
                rm.write(num(a), num(v))
            for r in g["reads"]:
                compared += 1
                bad += rm.read(num(r[0])) != num(r[1])
    return raw, compared, bad


def main():
    job, results = sys.argv[1], sys.argv[2]
    given = sys.argv[3] if len(sys.argv) > 3 else None
    checks = m.selftest()
    g = Gen()
    cats = edges(g)
    n_edge = len(g.groups)
    random_groups(g)
    fix_neighbours(g.groups)
    ids = [x["id"] for x in g.groups]
    assert len(set(ids)) == len(ids)
    for x in g.groups:
        del x["_end"], x["_n"]
    vec = {"runs": 3, "groups": g.groups, "status": {"STATUS": m.R_STATUS, "ADV_CYCLES": m.R_ADV_CYCLES,
                                                    "CTRL": m.R_CTRL}}
    text = json.dumps(vec, separators=(",", ":"))
    with open(f"{job}/vectors.json", "w") as f:
        f.write(text)
    n_rand = sum(i.startswith("rand_") for i in ids)
    metrics = {"vector_groups_made": len(ids), "rand_groups": n_rand, "edge_groups": n_edge,
               "edge_categories": len(cats), "model_selftest_checks": checks}
    metrics.update(g.stats)
    if given:
        raw, compared, bad = apply_given(given)
        same = int(raw == text.encode())
        metrics.update({"given_reads_compared": compared, "given_reads_disagreeing": bad,
                        "given_identical_to_made": same})
        print(f"given {given}: {compared} reads compared, {bad} disagree, identical to made: {bool(same)}")
        if bad or not same:
            sys.exit(1)
    with open(results, "w") as f:
        json.dump({"metrics": metrics,
                   "units": {k: ("checks" if k == "model_selftest_checks" else
                                 "categories" if k == "edge_categories" else
                                 "reads" if k.startswith("given_reads") else
                                 "bool" if k == "given_identical_to_made" else "groups") for k in metrics},
                   "design": {"what": "rtc_cal board vectors from tests/rtc_model.py (Python datetime)",
                              "seed": SEED, "edge_categories": cats,
                              "group": "writes CTRL=1, STATUS=3, SET_TIME, ALARM, [illegal SET_TIME/ALARM], ADV_N; "
                                       "reads TIME then STATUS once each"}}, f)
    print(f"{len(ids)} groups: {n_rand} random, {n_edge} edge in {len(cats)} categories: {cats}; stats {g.stats}")


if __name__ == "__main__":
    main()
