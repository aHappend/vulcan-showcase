#!/usr/bin/env python3
"""生成板测向量 tests/board_vectors.json（spec/architecture.md 第 5 节）。

  python3 tests/gen_board_vectors.py --write tests/board_vectors.json   # 生成并写文件
  python3 tests/gen_board_vectors.py --check tests/board_vectors.json   # 重新生成，逐字节比较（不同则退出码 1）

组成（固定随机种子 GEN_SEED，可复现）：
  BOARD_len_0000 .. BOARD_len_0064、BOARD_len_4033 .. BOARD_len_4096   129 组，每个长度一组（种子轮流 0、1、0xFFFFFFFF、随机）
  BOARD_rand_0001 .. BOARD_rand_5000                                   5,000 组，长度 0..4096 均匀、随机字节、随机 32 位种子
  BOARD_kat_000 .. BOARD_kat_255、BOARD_kat_final                       257 组，SMHasher VerificationTest；最终组期望直接是 0xB0F57EE3
  第一组（BOARD_len_0000：长度 0、种子 0）另读 ID（0x4D4D4833），并用 first 检查 run 1 里 COUNT = 1。
每组：写 SEED、LEN、DATA[0..ceil(LEN/8)-1]（末字里第 LEN 字节以后放非零随机字节）、CONTROL=0x1；
poll STATUS 直到 (STATUS & 0x3) == 0x2（most_reads 5000 ≥ 4096+64）；读 HASH，期望 {0, hash}；deltas COUNT +1。
期望值来自 tests/mmh3_ref.py（先自检 0xB0F57EE3）。生成后用按 spec 写的寄存器模型把整份文件重放 3 遍核对。
"""

import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mmh3_ref import KAT_VALUE, murmur3_x86_32, pack_words, selfcheck, verification_keys  # noqa: E402

GEN_SEED = 20261226
RUNS = 3
MOST_READS = 5000
N_RAND = 5000

ID, CONTROL, STATUS, SEED, LEN, HASH, COUNT, REJ_COUNT, IGN_COUNT, CYCLES = range(10)
DATA0 = 0x200
ID_VALUE = 0x4D4D4833
STATUS_REGS = {"STATUS": 2, "HASH": 5, "COUNT": 6, "REJ_COUNT": 7, "IGN_COUNT": 8, "CYCLES": 9}


def hx(v):
    return f"0x{v:x}"


def make_group(gid, data, seed, rng, pad=None, extra_reads=(), first=()):
    if pad is None:
        pad = bytes(rng.randrange(1, 256) for _ in range(8))
    words = pack_words(data, pad=pad)
    writes = [[SEED, hx(seed)], [LEN, hx(len(data))]]
    writes += [[DATA0 + k, hx(w)] for k, w in enumerate(words)]
    writes.append([CONTROL, "0x1"])
    h = murmur3_x86_32(data, seed)
    g = {"id": gid,
         "writes": writes,
         "poll": [{"register": STATUS, "expect": "0x2", "mask": "0x3", "most_reads": MOST_READS}],
         "reads": list(extra_reads) + [[HASH, hx(h)]],
         "deltas": [[COUNT, 1]]}
    if first:
        g["first"] = list(first)
    return g, h


def build():
    selfcheck()
    rng = random.Random(GEN_SEED)
    groups = []
    specials = [0x00000000, 0x00000001, 0xFFFFFFFF]

    # 边界组：长度 0..64、4033..4096
    lengths = list(range(0, 65)) + list(range(4033, 4097))
    for n, L in enumerate(lengths):
        seed = specials[n % 4] if n % 4 < 3 else rng.getrandbits(32)
        data = bytes(rng.getrandbits(8) for _ in range(L))
        if n == 0:
            assert L == 0 and seed == 0
            g, h = make_group(f"BOARD_len_{L:04d}", data, seed, rng,
                              extra_reads=[[ID, hx(ID_VALUE)]], first=[[COUNT, "0x1"]])
            assert h == 0
        else:
            g, _ = make_group(f"BOARD_len_{L:04d}", data, seed, rng)
        groups.append(g)

    # 随机组
    for n in range(1, N_RAND + 1):
        L = rng.randint(0, 4096)
        seed = rng.getrandbits(32)
        data = bytes(rng.getrandbits(8) for _ in range(L))
        g, _ = make_group(f"BOARD_rand_{n:04d}", data, seed, rng)
        groups.append(g)

    # KAT：缓冲照 C 程序的 key[]：key[0..i] = 0..i，其后为 0
    hashes = bytearray()
    for i, (key, seed) in enumerate(verification_keys()):
        g, h = make_group(f"BOARD_kat_{i:03d}", key, seed, rng, pad=bytes([i & 0xFF]) + bytes(7))
        groups.append(g)
        hashes += h.to_bytes(4, "little")
    g, h = make_group("BOARD_kat_final", bytes(hashes), 0, rng)
    assert h == KAT_VALUE and g["reads"][-1] == [HASH, hx(KAT_VALUE)]
    groups.append(g)

    return {"runs": RUNS, "groups": groups, "status": dict(STATUS_REGS)}


def dump(vec):
    # 一组一行，紧凑
    out = ['{"runs": %d, "status": %s, "groups": [' % (vec["runs"], json.dumps(vec["status"]))]
    gl = [json.dumps(g, separators=(",", ":")) for g in vec["groups"]]
    out.append(",\n".join(gl))
    out.append("]}")
    return "\n".join(out) + "\n"


def num(v):
    return int(v, 0) if isinstance(v, str) else int(v)


class RoleModel:
    """spec 第 3、4 节的寄存器级模型（计算在 START 被接受时即刻完成，足够核对向量的期望）。"""

    def __init__(self):
        self.r = {SEED: 0, LEN: 0, HASH: 0, COUNT: 0, REJ_COUNT: 0, IGN_COUNT: 0, CYCLES: 0}
        self.status = 0
        self.buf = [rng_word for rng_word in [0x0123456789ABCDEF] * 512]  # 复位后不定义：放非零垃圾

    def write(self, a, v):
        if a == CONTROL:
            if v & 2:
                self.status &= ~4
            if v & 1:
                if self.r[LEN] > 4096:
                    self.status |= 4
                    self.r[REJ_COUNT] += 1
                else:
                    L = self.r[LEN]
                    data = b"".join(w.to_bytes(8, "little") for w in self.buf)[:L]
                    self.r[HASH] = murmur3_x86_32(data, self.r[SEED])
                    self.r[COUNT] += 1
                    self.r[CYCLES] = L // 4 + 5
                    self.status = (self.status & 4) | 2
        elif a == SEED:
            self.r[SEED] = v & 0xFFFFFFFF
        elif a == LEN:
            self.r[LEN] = v
        elif DATA0 <= a < DATA0 + 512:
            self.buf[a - DATA0] = v

    def read(self, a):
        if a == ID:
            return ID_VALUE
        if a == STATUS:
            return self.status
        return self.r.get(a, 0) if a in self.r else 0


def replay(vec):
    m = RoleModel()
    reads = 0
    for run in range(vec["runs"]):
        for g in vec["groups"]:
            before = {a: m.read(a) for a, _ in g.get("deltas", [])}
            for a, v in g["writes"]:
                assert num(a) != CONTROL or num(v) in (0, 1, 2, 3)
                m.write(num(a), num(v))
            for p in g.get("poll", []):
                v = m.read(num(p["register"]))
                assert (v & num(p["mask"])) == num(p["expect"]) & num(p["mask"]), (g["id"], "poll")
            for a, e in g["reads"]:
                got = m.read(num(a))
                assert got == num(e), f"run {run} {g['id']}: reg {a} model {got:#x} expected {e}"
                reads += 1
            if run == 0:
                for a, e in g.get("first", []):
                    assert m.read(num(a)) == num(e), (g["id"], "first")
            for a, d in g.get("deltas", []):
                assert (m.read(num(a)) - before[num(a)]) % (1 << 64) == num(d), (g["id"], "delta")
            st = m.read(STATUS)
            assert st == 2, (g["id"], st)
    return reads


def census(vec):
    ids = [g["id"] for g in vec["groups"]]
    assert len(ids) == len(set(ids)), "组 id 重复"
    rand = [i for i in ids if i.startswith("BOARD_rand_")]
    lens = [i for i in ids if i.startswith("BOARD_len_")]
    kat = [i for i in ids if i.startswith("BOARD_kat_")]
    assert len(rand) == 5000 and rand == [f"BOARD_rand_{n:04d}" for n in range(1, 5001)]
    assert lens == [f"BOARD_len_{L:04d}" for L in list(range(65)) + list(range(4033, 4097))]
    assert kat == [f"BOARD_kat_{i:03d}" for i in range(256)] + ["BOARD_kat_final"]
    assert len(ids) == len(rand) + len(lens) + len(kat) == 5386, "向量里不能有别的组"
    # 每组 LEN 与 id 对得上
    for g in vec["groups"]:
        L = num(g["writes"][1][1])
        assert num(g["writes"][1][0]) == LEN
        nw = (L + 7) // 8
        assert len(g["writes"]) == 3 + nw, g["id"]
        if g["id"].startswith("BOARD_len_"):
            assert L == int(g["id"][10:]), g["id"]
        elif g["id"].startswith("BOARD_kat_") and g["id"] != "BOARD_kat_final":
            i = int(g["id"][10:])
            assert L == i and num(g["writes"][0][1]) == 256 - i, g["id"]
    final = vec["groups"][-1]
    assert final["id"] == "BOARD_kat_final" and num(final["reads"][-1][1]) == KAT_VALUE
    rl = [num(g["writes"][1][1]) for g in vec["groups"] if g["id"].startswith("BOARD_rand_")]
    seeds = {num(g["writes"][0][1]) for g in vec["groups"] if g["id"].startswith("BOARD_len_")}
    assert {0, 1, 0xFFFFFFFF} <= seeds
    rems = [sum(1 for L in rl if L % 4 == r) for r in range(4)]
    return {"groups": len(ids), "rand": len(rand), "len": len(lens), "kat": len(kat),
            "rand_len_min": min(rl), "rand_len_max": max(rl), "rand_len_mean": sum(rl) / len(rl),
            "rand_rem4": rems,
            "writes_per_run": sum(len(g["writes"]) for g in vec["groups"])}


def main(argv):
    if len(argv) != 3 or argv[1] not in ("--write", "--check"):
        print(__doc__)
        return 2
    vec = build()
    info = census(vec)
    nreads = replay(vec)
    text = dump(vec)
    path = Path(argv[2])
    if argv[1] == "--write":
        path.write_text(text)
        print(f"wrote {path} ({len(text)} bytes)")
    else:
        same = path.read_text() == text
        print(f"{path}: {'identical' if same else 'DIFFERS'} to a fresh generation")
        if not same:
            return 1
    print(json.dumps(info))
    print(f"model replay: {RUNS} runs, {nreads} compared reads, all held")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
