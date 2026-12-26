"""生成 bcd_conv 的板测向量 tests/board_vectors.json（固定种子，spec 第 6-8 节）。

用法：python3 tests/gen_board_vectors.py [输出文件]（默认 tests/board_vectors.json）

每组恰好一次启动：
  deltas（写前、读后各读一次）：START_COUNT +1、DONE_COUNT +1、ERR_COUNT +err；
  writes：BIN_IN 或 BCD_IN（约一半在被忽略的高位放非零值）；
  reads：先读回刚写的输入寄存器（spec 第 6 节必须的中间读：板上写是 posted 的），再读 STATUS、RESULT。
status：STATUS(3)、LAST_IN(8)。
组 id：
  BIN2BCD_bnd_<n>_<x>[_hi]、BIN2BCD_rnd_<n>、
  BCD2BIN_bnd_<n>_<v>[_hi]、BCD2BIN_rnd_<n>、
  BCD_ERR_dig_p<位>_<非法值>_r<其余位>、BCD_ERR_ovf_<n>_<v>、BCD_ERR_rnd_<a|b|c>_<n>。
每个 BCD_ERR 组后面紧跟一个 BIN2BCD 随机组（检查 ERR 在下一次启动时清 0）。
写出前：逐组检查三种空板（全 0、全 1、状态不变：读到组前的寄存器值、计数器不动）只看 reads 就不能通过，
按跨遍的循环顺序（上电后第一组对复位状态，第 k 遍第一组对上一遍最后一组之后的状态）；
再用逐沿寄存器模型按板上的访问顺序和 400 拍间隔重放整个文件 3 遍，核对每个期望。
"""

import json
import random
import sys
from collections import Counter

from bcd_ref import (RegModel, bin_to_bcd, bcd_to_bin, encode_bcd, MASK64, MAX_BIN,
                     R_BIN_IN, R_BCD_IN, R_STATUS, R_RESULT, R_START_COUNT, R_DONE_COUNT, R_ERR_COUNT,
                     R_LAST_IN, ST_DONE, ST_ERR, ST_DIR)
from bcd_cases import (boundary_values, legal_near_overflow, overflow_values, digit_illegal_cases,
                       rand_bin, rand_legal_bcd, rand_illegal_bcd, high_junk)

SEED = 0xB0A2D_2512
RUNS = 3
N_B2B_RANDOM = 20000
N_B2BIN_RANDOM = 20000
N_ERR_PER_CLASS = 800
STATUS_REGS = {"STATUS": R_STATUS, "LAST_IN": R_LAST_IN}


def h(v):
    return f"0x{v & MASK64:016x}"


class G:
    """一组：方向、写入数据（含高位）、id。期望值由参考函数算出。"""
    __slots__ = ("gid", "addr", "wdata", "cat")

    def __init__(self, gid, addr, wdata, cat):
        self.gid, self.addr, self.wdata, self.cat = gid, addr, wdata, cat

    def expect(self):
        if self.addr == R_BIN_IN:
            x = self.wdata & 0xFFFFFFFF
            return x, ST_DONE, bin_to_bcd(x), 0
        d = self.wdata & ((1 << 40) - 1)
        r, e = bcd_to_bin(d)
        return d, ST_DONE | ST_DIR | (ST_ERR if e else 0), r, e

    def to_json(self):
        inp, st, res, err = self.expect()
        return {"id": self.gid,
                "writes": [[self.addr, h(self.wdata)]],
                "reads": [[self.addr, h(inp)], [R_STATUS, h(st)], [R_RESULT, h(res)]],
                "deltas": [[R_START_COUNT, 1], [R_DONE_COUNT, 1], [R_ERR_COUNT, err]]}


def build(rng):
    hi = lambda direction: high_junk(rng, direction) if rng.random() < 0.5 else 0

    # 随机 BIN2BCD 池（其中一部分用作 BCD_ERR 组的紧跟组）
    b2b_pool = []
    for i in range(N_B2B_RANDOM):
        b2b_pool.append(G(f"BIN2BCD_rnd_{i:05d}", R_BIN_IN, rand_bin(rng) | hi(0), "BIN2BCD_rnd"))
    rng.shuffle(b2b_pool)
    follow = iter(b2b_pool)
    used = set()

    def follower():
        g = next(follow)
        used.add(g.gid)
        return g

    directed = []
    # 边界：先不带高位的一遍，再带高位的一遍（同值相邻会让“状态不变”的空板读到同样的值）
    bv = boundary_values()
    n = 0
    for with_hi in (False, True):
        for x in bv:
            w = x | (high_junk(rng, 0) if with_hi else 0)
            directed.append([G(f"BIN2BCD_bnd_{n:03d}_{x}" + ("_hi" if with_hi else ""), R_BIN_IN, w, "BIN2BCD_bnd")])
            n += 1
    cv = sorted(set(bv) | set(legal_near_overflow()))
    n = 0
    for with_hi in (False, True):
        for v in cv:
            w = encode_bcd(v) | (high_junk(rng, 1) if with_hi else 0)
            directed.append([G(f"BCD2BIN_bnd_{n:03d}_{v}" + ("_hi" if with_hi else ""), R_BCD_IN, w, "BCD2BIN_bnd")])
            n += 1
    for pos, val, rest, d in digit_illegal_cases():
        directed.append([G(f"BCD_ERR_dig_p{pos}_{val:X}_r{rest}", R_BCD_IN, d | hi(1), "BCD_ERR_dig"), follower()])
    for i, v in enumerate(overflow_values()):
        directed.append([G(f"BCD_ERR_ovf_{i:02d}_{v}", R_BCD_IN, encode_bcd(v) | hi(1), "BCD_ERR_ovf"), follower()])

    units = []
    for i in range(N_B2BIN_RANDOM):
        units.append([G(f"BCD2BIN_rnd_{i:05d}", R_BCD_IN, rand_legal_bcd(rng) | hi(1), "BCD2BIN_rnd")])
    classes = ['a', 'b', 'c'] * N_ERR_PER_CLASS
    rng.shuffle(classes)
    cnt = Counter()
    for cls in classes:
        units.append([G(f"BCD_ERR_rnd_{cls}_{cnt[cls]:04d}", R_BCD_IN, rand_illegal_bcd(rng, cls) | hi(1),
                        f"BCD_ERR_rnd_{cls}"), follower()])
        cnt[cls] += 1
    for g in b2b_pool:
        if g.gid not in used:
            units.append([g])
    rng.shuffle(units)
    groups = [g for u in directed + units for g in u]
    return groups, rng


def still_state_reads(state, g):
    """“状态不变”的空板：读到组前的寄存器值。"""
    inp_reg = state["bin_in"] if g.addr == R_BIN_IN else state["bcd_in"]
    return [inp_reg, state["status"], state["result"]]


def apply_state(state, g):
    inp, st, res, err = g.expect()
    if g.addr == R_BIN_IN:
        state["bin_in"] = inp
    else:
        state["bcd_in"] = inp
    state["status"], state["result"] = st, res


def fix_still(groups, rng):
    """逐组检查三种空板只看 reads 不能通过；随机组冲突时重抽数值（拒绝采样）。返回重抽次数。"""
    redraws = 0
    reset = {"bin_in": 0, "bcd_in": 0, "status": 0, "result": 0}
    state = dict(reset)
    for i, g in enumerate(groups):
        while True:
            inp, st, res, err = g.expect()
            want = [inp, st, res]
            ok_zero = any(w != 0 for w in want)
            ok_ones = any(w != MASK64 for w in want)
            ok_still = want != still_state_reads(state, g)
            if ok_zero and ok_ones and ok_still:
                break
            if "_rnd" not in g.gid:
                raise SystemExit(f"directed group {g.gid} (#{i}) passes a do-nothing board: "
                                 f"zero={not ok_zero} ones={not ok_ones} still={not ok_still}")
            redraws += 1
            hi = g.wdata & ~((1 << 32) - 1 if g.addr == R_BIN_IN else (1 << 40) - 1) & MASK64
            if g.cat == "BIN2BCD_rnd":
                g.wdata = rand_bin(rng) | hi
            elif g.cat == "BCD2BIN_rnd":
                g.wdata = rand_legal_bcd(rng) | hi
            else:
                g.wdata = rand_illegal_bcd(rng, g.cat[-1]) | hi
        apply_state(state, g)
    return redraws, state


def check_cyclic(groups):
    """跨遍：每一遍第一组对上一遍结束后的状态；上电后第一组对复位状态。"""
    reset = {"bin_in": 0, "bcd_in": 0, "status": 0, "result": 0}
    state = dict(reset)
    bad = []
    for run in range(RUNS):
        for i, g in enumerate(groups):
            inp, st, res, err = g.expect()
            want = [inp, st, res]
            if not (any(w != 0 for w in want) and any(w != MASK64 for w in want)
                    and want != still_state_reads(state, g)):
                bad.append((run, i, g.gid))
            # 计数器 deltas 在三种空板上也都失败（读到 0 变化）
            assert g.to_json()["deltas"][0][1] == 1 and g.to_json()["deltas"][1][1] == 1
            apply_state(state, g)
    return bad


def replay(doc, spacing):
    """按板的访问顺序（deltas 前读、writes、reads、deltas 后读、status）在逐沿模型上重放，返回失配数和第一个失配。"""
    m = RegModel()
    mism = 0
    first = None
    accesses = 0
    for run in range(doc["runs"]):
        for g in doc["groups"]:
            pre = {a: m.access(('r', a), spacing) for a, _ in g["deltas"]}
            for a, v in g["writes"]:
                m.access(('w', a, int(v, 16)), spacing)
            for a, v in g["reads"]:
                got = m.access(('r', a), spacing)
                if got != int(v, 16):
                    mism += 1
                    first = first or (run, g["id"], a, got, v)
            for a, dv in g["deltas"]:
                got = m.access(('r', a), spacing)
                if (got - pre[a]) & MASK64 != dv & MASK64:
                    mism += 1
                    first = first or (run, g["id"], a, got - pre[a], dv)
            for a in doc["status"].values():
                m.access(('r', a), spacing)
            accesses += 2 * len(g["deltas"]) + len(g["writes"]) + len(g["reads"]) + len(doc["status"])
    return mism, first, accesses


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "tests/board_vectors.json"
    rng = random.Random(SEED)
    groups, rng = build(rng)
    redraws, _ = fix_still(groups, rng)
    bad = check_cyclic(groups)
    if bad:
        raise SystemExit(f"{len(bad)} groups pass a do-nothing board across runs, first {bad[:3]}")
    # 每个 BCD_ERR 组后面紧跟 BIN2BCD 组
    for i, g in enumerate(groups):
        if g.gid.startswith("BCD_ERR"):
            assert groups[i + 1].gid.startswith("BIN2BCD"), g.gid
    # 合法/出错与 id 一致
    for g in groups:
        e = g.expect()[3]
        assert e == (1 if g.gid.startswith("BCD_ERR") else 0), g.gid
    ids = [g.gid for g in groups]
    assert len(set(ids)) == len(ids)

    doc = {"runs": RUNS, "groups": [g.to_json() for g in groups], "status": STATUS_REGS}
    for spacing in (400, 20):
        mism, first, acc = replay(doc, spacing)
        assert mism == 0, f"model replay at spacing {spacing}: {mism} mismatches, first {first}"
    mism16, first16, _ = replay(doc, 16)

    cats = Counter(g.cat for g in groups)
    hi_cnt = sum(1 for g in groups if g.wdata >> (32 if g.addr == R_BIN_IN else 40))
    with open(out, "w") as f:
        json.dump(doc, f, separators=(",", ":"))
    print(f"wrote {out}: {len(groups)} groups x {RUNS} runs, {acc // RUNS} accesses per run, {acc} in all")
    for k in sorted(cats):
        print(f"  {k}: {cats[k]}")
    print(f"  BIN2BCD total {cats['BIN2BCD_bnd'] + cats['BIN2BCD_rnd']}, "
          f"BCD2BIN total {cats['BCD2BIN_bnd'] + cats['BCD2BIN_rnd']}, "
          f"BCD_ERR total {sum(v for k, v in cats.items() if k.startswith('BCD_ERR'))}, "
          f"BCD_ERR random {sum(v for k, v in cats.items() if k.startswith('BCD_ERR_rnd'))}")
    print(f"  writes with non-zero ignored high bits: {hi_cnt}; still-board redraws: {redraws}")
    print(f"  model replay: spacing 400 and 20 all match; spacing 16: {mism16} mismatches (predicted: fails), "
          f"first {first16}")


if __name__ == "__main__":
    main()
