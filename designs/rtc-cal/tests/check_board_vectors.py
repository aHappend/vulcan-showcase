"""应用 rtc_cal 的板测向量：用寄存器级参考模型（tests/rtc_model.py）按文件顺序执行每组的写，
算出每组读 TIME、STATUS 应得的值，与向量文件里的期望逐一核对（3 遍，状态在组之间延续，与板上一样只在开头复位一次）。

经 compute 运行：python3 tests/check_board_vectors.py {results} <vectors.json>，同一文件作 compute 的 vectors 参数。
本组向量没有 DDR 读回，所以不写 outputs；不一致时以非 0 退出。
"""
from __future__ import annotations

import json
import sys

import rtc_model as m

MASK32 = 0xFFFF_FFFF


class RegModel:
    """spec/architecture.md 第 4–7 节的寄存器行为（推进瞬间完成；时序由仿真测试证明）。"""

    def __init__(self):
        self.time = m.RESET_TIME
        self.alarm = m.RESET_ALARM
        self.mode = 0
        self.flag = 0
        self.err = 0

    def write(self, addr: int, v: int):
        if addr == m.R_CTRL:
            self.mode = v & 1
        elif addr == m.R_STATUS:
            if v & m.ST_ALARM:
                self.flag = 0
            if v & m.ST_ERR:
                self.err = 0
        elif addr in (m.R_SET_TIME, m.R_ALARM):
            f, _wd, _top = m.unpack(v)
            if not m.valid(f):
                self.err = 1
            elif addr == m.R_SET_TIME:
                self.time = f
            else:
                self.alarm = f
        elif addr == m.R_ADV_N:
            if not self.mode:
                self.err = 1
                return
            n = v & MASK32
            if m.alarm_hit(self.time, self.alarm, n):
                self.flag = 1
            self.time = m.advance(self.time, n)

    def read(self, addr: int) -> int:
        if addr == m.R_TIME:
            return m.pack_time(self.time)
        if addr == m.R_STATUS:
            return self.flag * m.ST_ALARM | self.err * m.ST_ERR | self.mode * m.ST_MODE
        if addr == m.R_CTRL:
            return self.mode
        raise ValueError(f"本检查不预测寄存器 {addr} 的读值")


def num(x) -> int:
    return int(x, 16) if isinstance(x, str) else int(x)


def main():
    results, path = sys.argv[1], sys.argv[2]
    checks = m.selftest()
    with open(path) as f:
        vec = json.load(f)
    groups = vec["groups"]
    runs = vec.get("runs", 1)
    rm = RegModel()
    compared = 0
    bad = []
    for run in range(runs):
        for g in groups:
            for a, v in g["writes"]:
                rm.write(num(a), num(v))
            for r in g["reads"]:
                a, want = num(r[0]), num(r[1])
                assert len(r) == 2, f"{g['id']}: 本单的读不带掩码"
                got = rm.read(a)
                compared += 1
                if got != want and len(bad) < 20:
                    bad.append(f"run {run + 1} {g['id']} reg {a}: model {got:#x} file {want:#x}")
    ids = [g["id"] for g in groups]
    n_rand = sum(i.startswith("rand_") for i in ids)
    n_edge = sum(i.startswith("edge_") for i in ids)
    cats = sorted({i.split("_")[1] for i in ids if i.startswith("edge_")})
    metrics = {"vector_groups_applied": len(groups), "rand_groups": n_rand, "edge_groups": n_edge,
               "edge_categories": len(cats), "reads_compared": compared, "reads_disagreeing": len(bad),
               "model_selftest_checks": checks}
    with open(results, "w") as f:
        json.dump({"metrics": metrics,
                   "units": {"vector_groups_applied": "groups", "rand_groups": "groups", "edge_groups": "groups",
                             "edge_categories": "categories", "reads_compared": "reads",
                             "reads_disagreeing": "reads", "model_selftest_checks": "checks"},
                   "design": {"what": "applies the board vectors' writes in file order, runs times, to a register-level "
                                      "model of spec/architecture.md built on tests/rtc_model.py (Python datetime), and "
                                      "compares every TIME and STATUS read with the file's expectation",
                              "vectors": path, "runs": runs, "edge_categories": cats,
                              "disagreements": bad}}, f)
    print(f"{len(groups)} groups x {runs} runs, {compared} reads compared, {len(bad)} disagree")
    for b in bad:
        print(b)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
