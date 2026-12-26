#!/usr/bin/env python3
"""生成 sha256_host 的板测向量 tests/board_vectors.json（spec/architecture.md §9）。

固定种子，静态 JSON，不用 compute。用法（在工作区根目录）：
    python3 tests/gen_board_vectors.py            # 写 tests/board_vectors.json
    python3 tests/gen_board_vectors.py --check    # 只核对现有文件与重新生成的逐字节相同

每条消息一个向量组（共 506 组：spec/kat.json 的 4 条 NIST（kat_*）+ 500 条随机（rnd_NNN_lenL）
+ 额外 2 组（extra_len0、extra_len2048：长度区间的两端，不属于 500 条均匀随机））：
  writes: CTRL=0x1；ceil(L/8) 个 DATA（末字超出 L 的字节填随机非零）；
          每个 0 起下标为 8k（k>=1）且后面还有 DATA 的字之后，72 次写到未定义索引 0x100；END=L。
  poll  : STATUS 掩码 0x6 期望 0x4（DONE=1、BUSY=0），最多 400 次读。
  reads : LAST_LEN=L、WORD_COUNT=ceil(L/8)、ID、ID、STATUS（只比 [7:0] = 0x05）、DIGEST0..3。
  deltas: MSG_COUNT +1。
随机消息长度：500 条全部在 [0, 2048]（含两端）上均匀抽取（random.Random(SEED).randint）。期望摘要：随机消息用 hashlib；NIST 四条用 spec/kat.json 的 digest_hex，
并断言与 hashlib 一致。
"""
import hashlib
import json
import os
import random
import sys

SEED = 20261225
N_RANDOM = 500
MAX_LEN = 2048

ID_VAL = 0x5348413235360001
REG = dict(ID=0, STATUS=1, DATA=2, END=3, CTRL=4, MSG_COUNT=5, WORD_COUNT=6,
           ERR_COUNT=7, DIGEST0=8, LAST_LEN=12)
DUMMY = 0x100
N_DUMMY = 72          # BLOCK_CYCLES_MAX：写每拍到达时，下一个 DATA 也在 72 拍之后
POLL = [{"register": 1, "expect": "0x4", "mask": "0x6", "most_reads": 400}]  # DONE=1、BUSY=0
STATUS_EXPECT = 0x05  # WRITABLE=1, BUSY=0, DONE=1, ERR..=0, CLOSING=0

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def h64(v):
    return "0x%016x" % v


def message_words(msg, rng):
    n = (len(msg) + 7) // 8
    fill = bytes(rng.randint(1, 255) for _ in range(8 * n - len(msg)))
    b = msg + fill
    return [int.from_bytes(b[8 * k:8 * k + 8], "little") for k in range(n)]


def digest_words(d):
    return [int.from_bytes(d[8 * j:8 * j + 8], "little") for j in range(4)]


def group(gid, msg, digest, rng):
    L = len(msg)
    words = message_words(msg, rng)
    writes = [[REG["CTRL"], h64(1)]]
    for k, w in enumerate(words):
        writes.append([REG["DATA"], h64(w)])
        if k >= 8 and k % 8 == 0 and k + 1 < len(words):
            writes += [[DUMMY, h64(0)]] * N_DUMMY
    writes.append([REG["END"], h64(L)])
    reads = [[REG["LAST_LEN"], h64(L)],
             [REG["WORD_COUNT"], h64(len(words))],
             [REG["ID"], h64(ID_VAL)],
             [REG["ID"], h64(ID_VAL)],
             [REG["STATUS"], h64(STATUS_EXPECT), h64(0xFF)]]
    for j, dw in enumerate(digest_words(digest)):
        reads.append([REG["DIGEST0"] + j, h64(dw)])
    return {"id": gid, "writes": writes, "poll": POLL, "reads": reads,
            "deltas": [[REG["MSG_COUNT"], 1]]}


def build():
    rng = random.Random(SEED)
    with open(os.path.join(ROOT, "spec", "kat.json")) as f:
        kat = json.load(f)
    groups = []
    for v in kat["vectors"]:
        msg = v["message_ascii"].encode("ascii")
        assert len(msg) == v["length_bytes"], v["name"]
        d = bytes.fromhex(v["digest_hex"])
        assert hashlib.sha256(msg).digest() == d, v["name"]
        groups.append(group("kat_" + v["name"].lower(), msg, d, rng))
    lengths = [rng.randint(0, MAX_LEN) for _ in range(N_RANDOM)]
    for i, L in enumerate(lengths):
        msg = bytes(rng.getrandbits(8) for _ in range(L))
        groups.append(group("rnd_%03d_len%d" % (i, L), msg, hashlib.sha256(msg).digest(), rng))
    # 额外的两组（不属于 500 条均匀随机）：长度区间的两端
    for L in (0, MAX_LEN):
        msg = bytes(rng.getrandbits(8) for _ in range(L))
        groups.append(group("extra_len%d" % L, msg, hashlib.sha256(msg).digest(), rng))
    status = {"STATUS": REG["STATUS"], "MSG_COUNT": REG["MSG_COUNT"],
              "WORD_COUNT": REG["WORD_COUNT"], "ERR_COUNT": REG["ERR_COUNT"],
              "LAST_LEN": REG["LAST_LEN"]}
    return {"runs": 3, "groups": groups, "status": status}, lengths


def main():
    vec, lengths = build()
    text = json.dumps(vec, separators=(",", ":")) + "\n"
    out = os.path.join(ROOT, "tests", "board_vectors.json")
    if "--check" in sys.argv:
        with open(out) as f:
            same = f.read() == text
        print("same" if same else "DIFFERS")
        sys.exit(0 if same else 1)
    with open(out, "w") as f:
        f.write(text)
    w = sum(len(g["writes"]) for g in vec["groups"])
    r = sum(len(g["reads"]) + len(g["deltas"]) * 2 for g in vec["groups"])
    print("groups", len(vec["groups"]), "writes/run", w, "reads/run(+deltas)", r,
          "bytes", len(text))
    print("random lengths: min", min(lengths), "max", max(lengths),
          "mean %.1f" % (sum(lengths) / len(lengths)),
          "L%64 in {0,56..63}:", sum(1 for L in lengths if L % 64 in (0, 56, 57, 58, 59, 60, 61, 62, 63)),
          "L==0:", lengths.count(0), "L==2048:", lengths.count(2048))


if __name__ == "__main__":
    main()
