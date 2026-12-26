"""板测向量生成器（合同 BOARD 和假设“板测向量的规模和组成”；spec §10）。

用法（工作区根目录）：python3 tests/gen_board_vectors.py
写 tests/board_vectors.json 和 tests/board_vectors_stats.json，打印统计并断言覆盖。

做法（上一单的教训：分组多次调用生成器时坏法只轮到前三种，所以这里先排全局计划，再切组）：
  1. 1,000 个帧项排一个全局计划（plan_kinds）：约 1/3 坏项，七种坏法均分；洗牌后按顺序切给三种分频
     （DIV 100：375 个，DIV 868：250 个，DIV 16：375 个）。
  2. 每种分频一段：帧项按顺序装组，每组写进 TX_DATA ≤ 1000 字节（不切开帧项）；段末解析器若不在 HUNT，
     加一个注入帧错的 0x00 让它回 HUNT。
  3. 每种分频后一个溢出组合（另外生成的帧，同样的全局计划法）：A 组写 1000 字节不读，B 组写 24 字节正好满（1024），
     C 组再写约 100 字节全部溢出，然后读出 1024 个。
  4. 参考模型（tests/uart_ref.py）连续地吃整个字节流（跨组），算出每组 RX_LEVEL、每个 RX_DATA 读值和四个计数的增量。
每组：写 CTRL=1、DIV=d，写 TX_DATA，poll WAIT（0x08，mask 0x1，most_reads = ⌈1.25·N/960⌉+10，N 为线上拍数），
读 DIV、CTRL、RX_LEVEL、逐个 RX_DATA（0x07 重复列出）、最后一个空读；五个计数用 deltas。每遍末接收缓冲为空、解析器在 HUNT。
"""
import json
import math
import os
import random
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import uart_ref as ref  # noqa: E402

SEED = 0x4CC0BA
N_FRAMES = 1000
SECTIONS = ((100, 375), (868, 250), (16, 375))
OVF_FRAMES = 40                     # 每个溢出组合的帧项数（约 1,450 字节，取前 1,124 左右）
GROUP_MAX = 1000                    # 每组写进 TX_DATA 的字节上限（合同：≤ 1024）

ID, CTRL, DIV, STATUS, TX_LEVEL, RX_LEVEL, TX_DATA, RX_DATA, WAIT = 0, 1, 2, 3, 4, 5, 6, 7, 8
GOOD, BAD, FERR, OVF, TXDROP = 0x10, 0x11, 0x12, 0x13, 0x14
STATUS_REGS = {"STATUS": 3, "TX_LEVEL": 4, "RX_LEVEL": 5, "GOOD_CNT": 0x10, "BAD_CNT": 0x11,
               "FERR_CNT": 0x12, "OVF_CNT": 0x13, "TXDROP_CNT": 0x14}
ALL1 = (1 << 64) - 1


def h(v):
    return hex(v)


class Gen:
    def __init__(self):
        self.rng = random.Random(SEED)
        self.model = ref.RxModel()
        self.groups = []
        self.stats = {"frames_per_div": {}, "kinds_per_div": {}, "kinds_total": Counter(),
                      "overflow_sets": 0, "overflow_groups": 0, "overflow_bytes": 0, "overflow_frames": 0,
                      "groups_per_div": {}, "bytes_per_div": {}, "line_cycles_per_run": 0,
                      "aborts_in_frames": 0, "flush_bytes": 0, "abort_by_flush": 0, "tx_bytes_total": 0}
        self.last_read = {}            # 索引 -> 上一次读的期望值（自检“能失败”）

    def group(self, gid, D, items, pop=True):
        assert len(items) <= GROUP_MAX + 30, f"{gid}: {len(items)} 字节超过每组上限"
        assert len(items) <= 1024
        m = self.model
        c0 = m.counters()
        a0 = m.p.aborts
        m.receive_all(items)
        c1 = m.counters()
        writes = [[CTRL, "0x1"], [DIV, h(D)]] + [[TX_DATA, h(ref.tx_data_word(b, f))] for b, f in items]
        N = ref.char_cycles(items, D)
        self.stats["line_cycles_per_run"] += N
        most = math.ceil(1.25 * N / 960) + 10
        assert most >= math.ceil(N / 960) + 2
        reads = [[DIV, h(D)], [CTRL, "0x1"], [RX_LEVEL, h(len(m.buf))]]
        if not self.groups:
            reads.insert(0, [ID, h(0x5546524D00000002)])   # 复位值只在仿真里证（test_div_reg）；这里只读常数 ID
        if pop:
            while m.buf:
                reads.append([RX_DATA, h(m.pop())])
            reads.append([RX_DATA, h(0x80000000)])
        deltas = [[GOOD, (c1["good"] - c0["good"]) & 0xFFFFFFFF], [BAD, (c1["bad"] - c0["bad"]) & 0xFFFFFFFF],
                  [FERR, (c1["ferr"] - c0["ferr"]) & 0xFFFFFFFF], [OVF, (c1["ovf"] - c0["ovf"]) & 0xFFFFFFFF],
                  [TXDROP, 0]]
        g = {"id": gid, "writes": writes,
             "poll": [{"register": WAIT, "expect": "0x1", "mask": "0x1", "most_reads": most}],
             "reads": reads, "deltas": deltas}
        # 自检：至少一个读的期望值既不是 0、也不是全 1、也不是这个索引上一次的期望（board_check 的“空板”）
        ok = any(int(v, 16) not in (0, ALL1, self.last_read.get(i)) for i, v in reads)
        ok = ok or any(d != 0 for _, d in deltas)
        assert ok, f"{gid}: 这一组在什么都不做的板上也会通过"
        for i, v in reads:
            self.last_read[i] = int(v, 16)
        self.groups.append(g)
        self.stats["tx_bytes_total"] += len(items)
        return m.p.aborts - a0

    def section(self, D, kinds):
        st = self.stats
        st["frames_per_div"][D] = len(kinds)
        st["kinds_per_div"][D] = dict(Counter(kinds))
        st["kinds_total"].update(kinds)
        buf, gi = [], 0
        nbytes = 0
        for k in kinds:
            it = ref.make_item(self.rng, k)
            if len(buf) + len(it) > GROUP_MAX:
                st["aborts_in_frames"] += self.group(f"d{D}_g{gi:02d}", D, buf)
                nbytes += len(buf)
                gi += 1
                buf = []
            buf += it
        fl = ref.flush_items(self.predict_state(buf))
        st["flush_bytes"] += len(fl)
        a = self.group(f"d{D}_g{gi:02d}", D, buf + fl)
        nbytes += len(buf) + len(fl)
        st["abort_by_flush"] += len(fl)
        st["aborts_in_frames"] += a - len(fl)
        st["groups_per_div"][D] = gi + 1
        st["bytes_per_div"][D] = nbytes
        assert self.model.p.state == "HUNT" and not self.model.buf

    def predict_state(self, items):
        p = ref.Parser()
        mp = self.model.p
        p.__dict__.update({k: v for k, v in mp.__dict__.items()})
        for b, f in items:
            p.feed(b, f)
        return p.state

    def overflow_set(self, D, n_set):
        st = self.stats
        kinds = ref.plan_kinds(self.rng, OVF_FRAMES)
        seq = []
        for k in kinds:
            seq += ref.make_item(self.rng, k)
        assert len(seq) >= 1124, f"溢出组合 {D} 只有 {len(seq)} 字节"
        seq = seq[:1124 + 100]
        A, B, C = seq[:1000], seq[1000:1024], seq[1024:]
        C = C + ref.flush_items(self.predict_state(A + B + C))
        st["flush_bytes"] += len(C) - (len(seq) - 1024)
        assert not self.model.buf
        self.group(f"ovf{n_set}_d{D}_a", D, A, pop=False)
        assert len(self.model.buf) == 1000 and self.model.ovf == self.ovf0
        self.group(f"ovf{n_set}_d{D}_b_full", D, B, pop=False)
        assert len(self.model.buf) == 1024 and self.model.ovf == self.ovf0, "B 组之后应正好满、无溢出"
        o = self.model.ovf
        self.group(f"ovf{n_set}_d{D}_c", D, C, pop=True)
        assert self.model.ovf - o == len(C), "C 组的字节应全部溢出"
        assert self.model.p.state == "HUNT" and not self.model.buf
        self.ovf0 = self.model.ovf
        st["overflow_sets"] += 1
        st["overflow_groups"] += 3
        st["overflow_bytes"] += len(C)
        st["overflow_frames"] += OVF_FRAMES
        st["line_cycles_per_run"] += 0

    def build(self):
        kinds = ref.plan_kinds(self.rng, N_FRAMES)
        self.ovf0 = 0
        pos = 0
        for n_set, (D, n) in enumerate(SECTIONS):
            self.section(D, kinds[pos:pos + n])
            pos += n
            self.overflow_set(D, n_set)
        assert pos == N_FRAMES
        return {"runs": 3, "groups": self.groups, "status": STATUS_REGS}


def main():
    g = Gen()
    vec = g.build()
    st = g.stats
    m = g.model.counters()
    n_bad = sum(v for k, v in st["kinds_total"].items() if k != "good")
    acc = sum(len(x["writes"]) + len(x["reads"]) + 2 * len(x.get("deltas", [])) 
              for x in vec["groups"])
    polls = sum(p["most_reads"] for x in vec["groups"] for p in x.get("poll", []))
    summary = {
        "seed": SEED,
        "frames_main": N_FRAMES,
        "frames_per_div": st["frames_per_div"],
        "kinds_total": dict(st["kinds_total"]),
        "bad_items_main": n_bad,
        "bad_share_main": round(n_bad / N_FRAMES, 4),
        "kinds_per_div": st["kinds_per_div"],
        "min_kind_vs_bad_tenth": [min(st["kinds_total"][k] for k in ref.KINDS), n_bad / 10],
        "aborts_in_frames (帧内帧错作废，不含段末回 HUNT 的帧错字节)": st["aborts_in_frames"],
        "flush_bytes (段末回 HUNT 的帧错字节)": st["flush_bytes"],
        "overflow_sets": st["overflow_sets"],
        "overflow_groups": st["overflow_groups"],
        "overflow_bytes (丢掉的字节)": st["overflow_bytes"],
        "overflow_frames": st["overflow_frames"],
        "groups": len(vec["groups"]),
        "groups_per_div": st["groups_per_div"],
        "bytes_per_div": st["bytes_per_div"],
        "tx_bytes_per_run": st["tx_bytes_total"],
        "max_tx_bytes_per_group": max(sum(1 for w in x["writes"] if w[0] == TX_DATA) for x in vec["groups"]),
        "line_cycles_per_run": st["line_cycles_per_run"],
        "model_counts_per_run": m,
        "accesses_per_run_without_polls": acc,
        "poll_most_reads_sum": polls,
    }
    # ---- 断言（合同假设：约 1,000 帧，三种分频都有，约 1/3 坏帧，七种坏法各 ≥ 坏帧总数 1/10，有溢出组）
    assert sum(st["frames_per_div"].values()) == N_FRAMES
    assert set(st["frames_per_div"]) == {16, 100, 868}
    assert 0.30 <= n_bad / N_FRAMES <= 0.36, n_bad
    for k in ref.KINDS:
        assert st["kinds_total"][k] >= n_bad / 10, f"坏法 {k} 只有 {st['kinds_total'][k]} 个（< 坏帧 {n_bad} 的 1/10）"
        for D in st["kinds_per_div"]:
            assert st["kinds_per_div"][D].get(k, 0) >= 5, f"DIV {D} 的坏法 {k} 只有 {st['kinds_per_div'][D].get(k, 0)} 个"
    assert st["aborts_in_frames"] >= 0.8 * st["kinds_total"]["ferr_in"], st["aborts_in_frames"]
    assert st["overflow_sets"] == 3 and st["overflow_groups"] == 9 and st["overflow_bytes"] >= 300
    assert summary["max_tx_bytes_per_group"] <= 1024
    assert m["good"] > 500 and m["bad"] > 200 and m["ferr"] > 40 and m["ovf"] == st["overflow_bytes"]
    with open(os.path.join(HERE, "board_vectors.json"), "w") as f:
        json.dump(vec, f, separators=(",", ":"))
    with open(os.path.join(HERE, "board_vectors_stats.json"), "w") as f:
        json.dump(summary, f, indent=1, ensure_ascii=False)
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
