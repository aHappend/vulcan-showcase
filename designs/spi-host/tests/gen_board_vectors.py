"""生成 tests/board_vectors.json（合同 BOARD、REPLAY；spec 第 7 节 V-1..V-5）。

用法：python3 tests/gen_board_vectors.py [输出文件]（默认 tests/board_vectors.json）
      python3 tests/gen_board_vectors.py --draft 输出文件   （V-5 的草稿：几组，检查工具对重复读、别名、字段的处理）

每组一帧（V-1）：写 CONFIG、写 TX_DATA；读 K 次 WAIT（索引互不相同：工具在一组内对同一索引只读一次），
前 K-1 次只记录（busy 字段 0 或 1 都接受），第 K 次比较完整的 STATUS（不忙、TX 空、RX 有 1 项、path）；
再读 RX_DATA（valid=1 + 参考模型的数据，索引在 3 和别名 0x08000..0x0FFFF 里随机）、MEAS0、MEAS1、STATUS、ERR（0）；
COUNTS 用 deltas（每组 +0x0000_0001_0000_0001）。K = ceil(F/960) + 2，F = 3 + S + (2N-1)(DIV+1) + H（R-9、V-2）。
每遍第一组先写一次 path=0 的 CONFIG 再写本组 CONFIG（V-3），所以第 2、3 遍与第 1 遍相同（生成器模拟两遍核对）。
配置全随机：DIV 0..255 均匀、S/H 1..255 均匀（另把端点各强制放进若干组）、四模式、三帧长、两位序、四片选；
通路成段：回环段 1..12 帧、从机段 2..40 帧（V-4），段内配置照样随机。
"""

import json
import random
import sys

import spi_ref as R

SEED = 0x5B1_2025
N_GROUPS = 10000
STATUS_REGS = {"STATUS": R.STATUS, "ERR": R.ERR, "COUNTS": R.COUNTS, "LEVELS": R.LEVELS}
COUNTS_DELTA = (1 << 32) | 1
ANY_BUSY = [{"mask": "0x1", "values": ["0x0", "0x1"]}]


def h(x):
    return f"{x:#x}"


def make_plan(rng):
    # 通路成段
    paths = []
    p = rng.getrandbits(1)
    while len(paths) < N_GROUPS:
        n = rng.randint(2, 40) if p == 1 else rng.randint(1, 12)
        paths += [p] * n
        p ^= 1
    paths = paths[:N_GROUPS]
    cfgs = []
    for i in range(N_GROUPS):
        cfgs.append(R.Cfg(cpol=rng.getrandbits(1), cpha=rng.getrandbits(1), n=rng.choice((8, 16, 32)),
                          lsb=rng.getrandbits(1), path=paths[i], cs=rng.randint(0, 3), div=rng.randint(0, 255),
                          setup=rng.randint(1, 255), hold=rng.randint(1, 255)))
    # 端点各强制 30 组（不同的组）
    idx = rng.sample(range(N_GROUPS), 30 * 8)
    k = 0
    for field, vals in (("div", (0, 1, 2, 255)), ("setup", (1, 255)), ("hold", (1, 255))):
        for v in vals:
            for _ in range(30):
                setattr(cfgs[idx[k]], field, v)
                k += 1
    txs = [rng.getrandbits(32) for _ in range(N_GROUPS)]
    return cfgs, txs


def expected(cfgs, txs, fm):
    """一遍的期望 RX；fm 带着上一遍末尾的状态进来（V-3 的前缀写在这里模拟）。"""
    out = []
    for i, (c, w) in enumerate(zip(cfgs, txs)):
        if i == 0:
            fm.config_accepted(0)
        fm.config_accepted(c.path)
        out.append(fm.frame(c, w))
    return out


def build(rng, cfgs, txs):
    fm = R.FrameModel()
    rx1 = expected(cfgs, txs, fm)
    rx2 = expected(cfgs, txs, fm)
    assert rx1 == rx2, "V-3：第 2 遍的期望与第 1 遍不同"
    pre = R.Cfg(path=0, div=0, setup=1, hold=1).word()
    groups = []
    stats = {k: 0 for k in ("slave", "loop", "echo", "zero_after_switch", "longer", "shorter", "same",
                            "order_changed", "accesses_reads", "accesses_writes", "wait_reads")}
    prev_slave = None
    prev_path = None
    for i, (c, w) in enumerate(zip(cfgs, txs)):
        writes = []
        reads = []
        if i == 0:
            writes.append([R.CONFIG, h(pre)])
            reads.append([R.ID, h(R.ID_VALUE)])
        writes.append([R.CONFIG, h(c.word())])
        writes.append([R.TX_DATA, h(w)])
        k = R.wait_reads_needed(c)
        widx = rng.sample(range(R.WAIT_LO, R.WAIT_HI + 1), k)
        for a in widx[:-1]:
            reads.append([a, "0x0", ANY_BUSY])
        reads.append([widx[-1], h(0x2 | c.path << 6)])
        rxi = R.RX_DATA if rng.random() < 0.3 else rng.randint(R.RX_ALIAS_LO, R.RX_ALIAS_HI)
        reads.append([rxi, h(1 << 32 | rx1[i])])
        m0, m1 = R.meas_expect(c)
        reads.append([R.MEAS0, h(m0)])
        reads.append([R.MEAS1, h(m1)])
        reads.append([R.STATUS, h(0xA | c.path << 6)])
        reads.append([R.ERR, "0x0"])
        groups.append({"id": f"frame_{i:05d}", "writes": writes, "reads": reads,
                       "deltas": [[R.COUNTS, COUNTS_DELTA]]})
        stats["accesses_reads"] += len(reads)
        stats["accesses_writes"] += len(writes)
        stats["wait_reads"] += k
        # V-4 统计
        if c.path == 1:
            stats["slave"] += 1
            if i == 0 or prev_path != 1:
                stats["zero_after_switch"] += 1
                assert rx1[i] == 0, f"组 {i}：切换后第一帧应回 0"
                prev_slave = None
            if prev_slave is not None:
                stats["echo"] += 1
                pn, plsb, pw = prev_slave
                stats["longer" if c.n > pn else "shorter" if c.n < pn else "same"] += 1
                if c.lsb != plsb:
                    stats["order_changed"] += 1
                assert rx1[i] == pw & R.mask(min(pn, c.n)), f"组 {i}：回显期望自检失败"
            prev_slave = (c.n, c.lsb, w)
        else:
            stats["loop"] += 1
            assert rx1[i] == w & R.mask(c.n)
            prev_slave = None
        prev_path = c.path
    return groups, stats


def coverage(cfgs):
    cov = {}
    for name, f in (("div", lambda c: c.div), ("setup", lambda c: c.setup), ("hold", lambda c: c.hold),
                    ("mode", lambda c: c.mode), ("n", lambda c: c.n), ("lsb", lambda c: c.lsb),
                    ("cs", lambda c: c.cs), ("path", lambda c: c.path)):
        d = {}
        for c in cfgs:
            d[f(c)] = d.get(f(c), 0) + 1
        cov[name] = d
    return cov


def main(argv):
    if len(argv) > 1 and argv[1] == "--draft":
        return draft(argv[2])
    out = argv[1] if len(argv) > 1 else "tests/board_vectors.json"
    rng = random.Random(SEED)
    cfgs, txs = make_plan(rng)
    groups, st = build(rng, cfgs, txs)
    cov = coverage(cfgs)
    # V-4：断言各类情况的数量
    checks = [("从机帧", st["slave"], 3500), ("回环帧", st["loop"], 2000), ("真正回显上一帧的帧", st["echo"], 3000),
              ("回显帧长变长", st["longer"], 500), ("回显帧长变短", st["shorter"], 500), ("回显帧长不变", st["same"], 500),
              ("回显位序改变", st["order_changed"], 1000), ("切换后第一帧回 0", st["zero_after_switch"], 100)]
    for v in (0, 1, 2, 255):
        checks.append((f"DIV={v}", cov["div"].get(v, 0), 20))
    for f in ("setup", "hold"):
        for v in (1, 255):
            checks.append((f"{f}={v}", cov[f].get(v, 0), 20))
    for m in range(4):
        checks.append((f"模式 {m}", cov["mode"].get(m, 0), 1500))
    for n in (8, 16, 32):
        checks.append((f"帧长 {n}", cov["n"].get(n, 0), 2000))
    for s in range(4):
        checks.append((f"片选 {s}", cov["cs"].get(s, 0), 1500))
    for lsb in (0, 1):
        checks.append((f"位序 {'lsb' if lsb else 'msb'}", cov["lsb"].get(lsb, 0), 3000))
    checks.append(("DIV 不同取值", len(cov["div"]), 256))
    checks.append(("S 不同取值", len(cov["setup"]), 255))
    checks.append(("H 不同取值", len(cov["hold"]), 255))
    for name, got, lo in checks:
        print(f"  {name}: {got}（至少 {lo}）")
        assert got >= lo, f"V-4：{name} 只有 {got}，至少 {lo}"
    total_cycles = sum(R.busy_after_write(c) for c in cfgs)
    print(f"组 {len(groups)}；每遍 写 {st['accesses_writes']}、读 {st['accesses_reads']}（WAIT {st['wait_reads']}）；"
          f"帧拍数合计 {total_cycles}（每遍）")
    doc = {"runs": 3, "groups": groups, "status": STATUS_REGS}
    with open(out, "w") as f:
        json.dump(doc, f, separators=(",", ":"))
    print(f"写出 {out}")


def draft(out):
    """V-5 草稿：4 组。A：同一 WAIT 索引读 3 次；B：3 个不同 WAIT 别名；C：RX 别名 + 掩码/字段；D：普通一帧。"""
    c = R.Cfg(n=32, div=255, setup=255, hold=255)     # F = 16641：K = 20
    c2 = R.Cfg(n=8, div=0, setup=1, hold=1, cs=2)
    w = 0x1234_5678
    m0, m1 = R.meas_expect(c)
    m0b, m1b = R.meas_expect(c2)
    groups = [
        {"id": "draft_a", "writes": [[R.CONFIG, h(R.Cfg(path=0).word())], [R.CONFIG, h(c.word())], [R.TX_DATA, h(w)]],
         "reads": [[R.WAIT_LO, "0x0", ANY_BUSY], [R.WAIT_LO, "0x0", ANY_BUSY], [R.WAIT_LO, "0x0", ANY_BUSY]],
         "observe": [R.MEAS0], "deltas": [[R.COUNTS, 0]]},
        {"id": "draft_b", "writes": [],
         "reads": [[R.WAIT_LO + 1 + i, "0x0", ANY_BUSY] for i in range(19)] + [[R.WAIT_LO + 100, "0x2"],
                   [R.RX_DATA, h(1 << 32 | w)], [R.MEAS0, h(m0)], [R.MEAS1, h(m1)]],
         "deltas": [[R.COUNTS, COUNTS_DELTA]]},
        {"id": "draft_c", "writes": [[R.CONFIG, h(c2.word())], [R.TX_DATA, h(0xA5)]],
         "reads": [[R.WAIT_LO + 7, "0x2"], [R.RX_ALIAS_LO + 0x123, h(1 << 32 | 0xA5), "0x1FFFFFFFF"],
                   [R.MEAS0, h(m0b), [{"mask": "0xFFFF", "values": [h(2)]}, {"mask": "0xFFFF0000", "ranges": [["0x2", "0x2"]]}]],
                   [R.MEAS1, h(m1b)], [R.STATUS, "0xA"], [R.ERR, "0x0"]],
         "deltas": [[R.COUNTS, COUNTS_DELTA]]},
        {"id": "draft_d", "writes": [[R.CONFIG, h(c2.copy(path=1).word())], [R.TX_DATA, h(0x3C)]],
         "reads": [[R.WAIT_LO + 9, "0x0", ANY_BUSY], [R.WAIT_LO + 10, "0x42"], [R.RX_DATA, h(1 << 32)],
                   [R.STATUS, "0x4a"]],
         "first": [[R.ID, h(R.ID_VALUE)]], "deltas": [[R.COUNTS, COUNTS_DELTA]]},
    ]
    doc = {"runs": 3, "groups": groups, "status": STATUS_REGS}
    with open(out, "w") as f:
        json.dump(doc, f, indent=1)
    print(f"草稿 {out}：{len(groups)} 组")


if __name__ == "__main__":
    main(sys.argv)
