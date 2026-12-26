"""生成 tests/board_vectors.json（spec/architecture.md §8）。

用法：python3 tests/gen_board_vectors.py [输出路径]（默认 tests/board_vectors.json）。
build() 返回文件的字节，tests/count_board_vectors.py 用它重生成后逐字节对照。

每组一次运算：写 OP_A、OP_B、SHAMT、OPCODE，读 RESULT（期望 = 参考模型）。
可失败规则：读到的 64 位字为 {32'h0, x}，所以永远不是 64 位全 1；一个读在“什么都不做”的板子上能失败，
当且仅当其期望不为 0 且不等于上一次读同一索引的期望（跨遍循环：第一组对照文件最后一组和复位后的 0）。
spec §8 更保守：RESULT 的期望为 0、0xFFFFFFFF 或等于上一次 RESULT 期望时，同组加读 OP_A 或 OP_B 中
期望不为 0、不为 0xFFFFFFFF、不等于上一次读该索引期望的一个；两个都不满足时（只有 FSR 的 (F,F)、(F,0)、(0,F)
这类组），只要组里有一个读按上面的可失败规则能失败就行；一个都没有就把这组挪到后面。
"""

import json
import random
import sys
from collections import deque

from shifter_ref import EDGE, MASK32, OPS, shift

SEED = 20261226
N_RANDOM = 64
A, B, SHAMT, OPC, RESULT = 0, 1, 2, 3, 4


def plan_groups(rng):
    groups = []  # (id, op, s, a, b, kind)
    for op in range(6):
        for s in range(32):
            for r in range(N_RANDOM):
                a, b = rng.getrandbits(32), rng.getrandbits(32)
                groups.append((f"BOARD_{OPS[op]}_s{s:02d}_r{r:03d}", op, s, a, b, "r"))
            if op < 5:
                for k, a in enumerate(EDGE):
                    b = 0
                    while b == 0:
                        b = rng.getrandbits(32)
                    groups.append((f"BOARD_{OPS[op]}_s{s:02d}_e{k:03d}", op, s, a, b, "e"))
            else:
                k = 0
                for a in EDGE:
                    for b in EDGE:
                        if a == 0 and b == 0:
                            continue  # spec §8：(0,0) 在板上不可能失败，留给仿真
                        groups.append((f"BOARD_FSR_s{s:02d}_e{k:03d}", op, s, a, b, "e"))
                        k += 1
    return groups


def strong(v, prev):
    return v != 0 and v != MASK32 and v != prev


def can_fail(v, prev):
    return v != 0 and v != prev


def order_and_reads(groups, rng):
    pool = deque(groups)
    rng.shuffle(pool)
    out = []  # (group, reads[(idx, want)])
    last = {A: 0, B: 0, RESULT: 0}
    prev_op = prev_s = None
    while pool:
        placed = False
        for relax in (False, True):
            limit = min(len(pool), 400)
            for k in range(limit):
                g = pool[k]
                _, op, s, a, b, _ = g
                if not relax and (op == prev_op or s == prev_s):
                    continue
                res = shift(op, a, b, s)
                reads = [(RESULT, res)]
                if not strong(res, last[RESULT]):
                    if strong(a, last[A]):
                        reads.append((A, a))
                    elif strong(b, last[B]):
                        reads.append((B, b))
                    elif not can_fail(res, last[RESULT]):
                        if can_fail(a, last[A]):
                            reads.append((A, a))
                        elif can_fail(b, last[B]):
                            reads.append((B, b))
                        else:
                            continue  # 挪到后面
                del pool[k]
                out.append((g, reads))
                for idx, v in reads:
                    last[idx] = v
                prev_op, prev_s = op, s
                placed = True
                break
            if placed:
                break
        if not placed:
            raise RuntimeError(f"cannot place any of the {len(pool)} remaining groups")
    return out


def verify_cyclic(out, runs=3):
    """按 runs 遍循环核对：每组至少一个读能失败；也核对期望就是参考模型。"""
    last = {A: 0, B: 0, RESULT: 0}
    for run in range(runs):
        for (gid, op, s, a, b, _), reads in out:
            regs = {A: a, B: b, SHAMT: s, OPC: op}
            ok = False
            for idx, v in reads:
                want = shift(op, a, b, s) if idx == RESULT else regs[idx]
                assert v == want, (gid, idx, v, want)
                if can_fail(v, last[idx]):
                    ok = True
                last[idx] = v
            assert ok, f"run {run + 1}: group {gid} cannot fail on a do-nothing board"


def build() -> bytes:
    rng = random.Random(SEED)
    groups = plan_groups(rng)
    out = order_and_reads(groups, rng)
    verify_cyclic(out)  # 含第一组对照上一遍最后一组
    file_groups = []
    for (gid, op, s, a, b, _), reads in out:
        file_groups.append({
            "id": gid,
            "writes": [[A, f"0x{a:08x}"], [B, f"0x{b:08x}"], [SHAMT, f"0x{s:02x}"], [OPC, f"0x{op:x}"]],
            "reads": [[idx, f"0x{v:08x}"] for idx, v in reads],
        })
    doc = {"runs": 3, "groups": file_groups, "status": {"ID": 7, "OPCODE": 3, "SHAMT": 2}}
    return (json.dumps(doc, separators=(",", ":")) + "\n").encode()


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "tests/board_vectors.json"
    data = build()
    with open(path, "wb") as f:
        f.write(data)
    doc = json.loads(data)
    n_extra = sum(1 for g in doc["groups"] if len(g["reads"]) > 1)
    print(f"{path}: {len(doc['groups'])} groups, {n_extra} with an extra operand read, {len(data)} bytes")


if __name__ == "__main__":
    main()
