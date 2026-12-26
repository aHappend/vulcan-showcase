"""enc8b10b 板测向量的生成与核对程序（compute 程序）。

板测向量是 tests/board_vectors.json（静态文件，sha256 5ab4bdf0…40f9：与 [engine job] 生成、[engine job] 上板所用的
字节相同）。本程序有两种用法：
- 核对（compute，带 vectors=tests/board_vectors.json）：
    python3 tests/gen_board_vectors.py tests/ref8b10b.py tests/enc8b10b_model.py tests/ip_code8b10b.py
            --verify tests/board_vectors.json {results} {job}
  重新生成全部期望值，要求与给定文件逐字节相同，再从该文件本身数出下面两个计数，写进 {results}；不写任何向量文件。
- 离线生成（只在 shell 里用，不作证据）：给 --make <路径>，把向量写到该路径。不给 --make 也不给 --verify 时什么都不写。
{results} 报告：
- board_stream_bytes：环回组里写入的 TX_BYTE 个数之和，且每个写入都在同组里有一次 POP 读按参考模型逐位比对；
- board_decode_cases：解码组里“一次 RD 写（只设解码器一侧）+ 一次 RX_CODE 写”的用例个数之和，每个用例在同组里有一次
  POP 读逐位比对；另核对 1024 码组 × {RD-, RD+} 的 2048 个组合各出现恰好一次；
- ref_crosscheck_cases / ref_crosscheck_mismatches：参考模型 ref8b10b 与 IP 库 code8b10b.py（第二来源）逐项比对的项数与不一致数。
期望值全部来自 ref8b10b（IEEE 802.3 第 36 条），经寄存器级模型 enc8b10b_model（spec/architecture.md §3–§5）按板上的访问
顺序逐组重放得出（访问间隔 0、1、4、16 拍各重放一遍，期望值必须相同）。
"""

import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ip_code8b10b as ip  # noqa: E402
import ref8b10b as ref  # noqa: E402
from enc8b10b_model import (CLEAR, CNT_CERR, CNT_DERR, CNT_KERR, ID, ID_VALUE, POP, RD, RX_CODE, STATUS,  # noqa: E402
                            TOTAL, TX_BYTE, RegModel)

STREAM_SEED = 0xB0A2D
STREAM_GROUPS = 1563        # × 64 = 100,032 字节
GAPS = (0, 1, 4, 16)        # 模型按这几种访问间隔（空拍数）各重放一遍，期望值必须全都相同（与节奏无关）
SETTLE = [ID, ID]           # 每组写完后、第一次读结果之前的两次无副作用读：读离最后一次写 >= L=2 拍（spec §3 规则 5）
STATUS_REGS = {"STATUS": STATUS, "CNT_CERR": CNT_CERR, "CNT_DERR": CNT_DERR, "CNT_KERR": CNT_KERR, "TOTAL": TOTAL,
               "RD": RD}


def h(v):
    return f"0x{v:x}"


def stream(n, seed):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        r = rng.random()
        if r < 0.10:
            out.append(rng.choice(ref.LEGAL_K) | 0x100)
        elif r < 0.11:
            out.append(rng.choice(ref.ILLEGAL_K) | 0x100)
        else:
            out.append(rng.randrange(256))
    return out


class Board:
    """按板上的访问顺序驱动模型：deltas 读（组前）→ writes → reads → deltas 读（组后）→ status 读。"""

    def __init__(self, gap):
        self.gap = gap
        self.m = RegModel()
        self.last = {}  # 每个索引上一次读到的值（做“不做事的板子”检查）

    def acc(self, op):
        v = self.m.step(op)
        for _ in range(self.gap):
            self.m.step(None)
        if op[0] == "r":
            self.last[op[1]] = v
        return v

    def group(self, gid, writes, reads, deltas=()):
        prev = dict(self.last)
        before = {i: self.acc(("r", i)) for i, _ in deltas}
        for i, d in writes:
            self.acc(("w", i, d))
        got = [self.acc(("r", i)) for i in reads]
        for i, ch in deltas:
            after = self.acc(("r", i))
            assert (after - before[i]) % (1 << 64) == ch, f"{gid}: 模型 delta {i} = {after - before[i]}，应 {ch}"
        for i in STATUS_REGS.values():
            self.acc(("r", i))
        return got, prev


def can_fail(gid, reads, got, prev):
    """组内至少一个读的期望不是 0、不是全 1、也不等于该索引在组前最后一次读到的值。"""
    for i, v in zip(reads, got):
        if v not in (0, (1 << 64) - 1) and prev.get(i) != v:
            return True
    raise AssertionError(f"{gid}: 不做事的板子也能通过")


def count_file(v):
    """从向量文件本身数：环回组里 TX_BYTE 写的个数（要求每个都有一次 POP 读），解码组里 (解码器 RD 写, RX_CODE 写)
    用例个数（要求每个都有一次 POP 读，且 1024 码组 x 2 RD 各恰好一次）。"""
    stream_bytes, cases, seen = 0, 0, set()
    for g in v["groups"]:
        w = [(i, int(d, 16)) for i, d in g["writes"]]
        pops = sum(1 for r in g["reads"] if r[0] == POP)
        if g["id"].startswith("loop_"):
            n = sum(1 for i, _ in w if i == TX_BYTE)
            assert n == pops, f"{g['id']}: {n} 个 TX_BYTE、{pops} 次 POP"
            stream_bytes += n
        elif g["id"].startswith("dec_"):
            n = 0
            for (i1, d1), (i2, d2) in zip(w, w[1:]):
                if i1 == RD and d1 >> 9 & 1 and i2 == RX_CODE:
                    n += 1
                    seen.add((d2 & 0x3FF, d1 >> 1 & 1))
            assert n == pops == sum(1 for i, _ in w if i == RX_CODE), f"{g['id']}: 用例 {n}、POP {pops}"
            cases += n
    assert len(seen) == cases == 2048, f"解码用例 {cases}，不同的 (码组, RD) {len(seen)}"
    return stream_bytes, cases


def main():
    results_path, job = sys.argv[-2], sys.argv[-1]
    n_x, bad = ref.check_against_ip(ip)
    if bad:
        raise SystemExit(f"参考模型与 IP 表不一致 {len(bad)} 项：{bad[:5]}")

    boards = [Board(g) for g in GAPS]
    groups = []
    stream_bytes = 0
    decode_cases = 0
    seen = set()

    def add(gid, writes, reads, deltas=()):
        outs = [b.group(gid, writes, reads, deltas) for b in boards]
        got, prev = outs[0]
        for g_, (o, _) in zip(GAPS, outs):
            diff = [k for k, (x, y) in enumerate(zip(got, o)) if x != y]
            assert not diff, (f"{gid}: 访问间隔 {g_} 拍与 0 拍读得不同（第 {diff[0]} 个读，索引 {reads[diff[0]]}：" 
                              f"{o[diff[0]]:#x} / {got[diff[0]]:#x}）")
        assert all(v == ID_VALUE for v in got[:len(SETTLE)]), f"{gid}: 组首 ID 读不是 ID"
        can_fail(gid, reads, got, prev)
        g = {"id": gid, "writes": [[i, h(d)] for i, d in writes], "reads": [[i, h(v)] for i, v in zip(reads, got)]}
        if deltas:
            g["deltas"] = [[i, ch] for i, ch in deltas]
        groups.append(g)
        got = got[len(SETTLE):]
        return got

    # 1：10 万字节随机环回流，每组 64 字节，接续一条长流（第一组末尾另读 ID：单独一组只读常数的 ID，
    #    “组内寄存器不变”的板子也能通过，[engine job] 判它不能失败）
    data = stream(STREAM_GROUPS * 64, STREAM_SEED)
    rd = 0
    kerr_total = 0
    for gi in range(STREAM_GROUPS):
        chunk = data[gi * 64:(gi + 1) * 64]
        writes = [(RD, 0x300 | rd | rd << 1), (CLEAR, 0xF)] + [(TX_BYTE, b) for b in chunk]
        reads = SETTLE + [STATUS] + [POP] * 64 + [CNT_CERR, CNT_DERR, CNT_KERR, RD]
        got = add(f"loop_{gi:04d}", writes, reads, deltas=[(TOTAL, 64)])
        # 独立于寄存器模型，按码表直接核对每一项
        assert got[0] == 64, f"loop_{gi}: STATUS {got[0]}"
        kerr = 0
        for b, e in zip(chunk, got[1:65]):
            code, ke, nrd = ref.encode(b & 0xFF, b >> 8, rd)
            dk = int(bool(b >> 8) and not ke)
            want = 1 << 31 | nrd << 23 | nrd << 22 | ke << 21 | dk << 18 | (b & 0xFF) << 10 | code
            assert e == want, f"loop_{gi}: 模型条目 {e:#x} 与码表 {want:#x} 不同"
            rd = nrd
            kerr += ke
            stream_bytes += 1
        assert got[65:69] == [0, 0, kerr, rd | rd << 1]
        kerr_total += kerr

    # 2：1024 码组 × RD-/RD+ 直接解码，每组 64 个用例（RD 写只设解码器一侧，再写 RX_CODE）
    for rd in (0, 1):
        for gi in range(16):
            codes = list(range(gi * 64, gi * 64 + 64))
            writes = [(RD, 0x300), (CLEAR, 0xF)]
            for c in codes:
                writes += [(RD, 0x200 | rd << 1), (RX_CODE, c)]
            reads = SETTLE + [STATUS] + [POP] * 64 + [CNT_CERR, CNT_DERR, CNT_KERR, RD]
            got = add(f"dec_{'mp'[rd]}_{gi:02d}", writes, reads, deltas=[(TOTAL, 64)])
            assert got[0] == 64
            ce_n = de_n = 0
            for c, e in zip(codes, got[1:65]):
                byte, k, ce, de, drd = ref.decode(c, rd)
                want = 1 << 31 | 1 << 24 | drd << 23 | de << 20 | ce << 19 | k << 18 | byte << 10 | c
                assert e == want, f"dec {c:#x} RD{rd}: 模型条目 {e:#x} 与码表 {want:#x} 不同"
                ce_n += ce
                de_n += de
                decode_cases += 1
                seen.add((c, rd))
            assert got[65:69] == [ce_n, de_n, 0, drd << 1], f"dec_{rd}_{gi}: {got[65:69]}"
    assert len(seen) == 2048 and decode_cases == 2048

    vectors = {"runs": 3, "groups": groups, "status": STATUS_REGS}
    text = json.dumps(vectors, separators=(",", ":"))
    mode = "make"
    if "--verify" in sys.argv:
        # 核对模式：不写向量；给定的向量文件必须与重新生成的逐字节相同，两个计数从该文件本身数出
        mode = "verify"
        vpath = sys.argv[sys.argv.index("--verify") + 1]
        with open(vpath) as f:
            given = f.read()
        if given != text:
            raise SystemExit(f"{vpath} 与重新生成的向量不同")
        stream_bytes, decode_cases = count_file(json.loads(given))
    elif "--make" in sys.argv:
        with open(sys.argv[sys.argv.index("--make") + 1], "w") as f:
            f.write(text)
    accesses = sum(len(g["writes"]) + len(g["reads"]) + 2 * len(g.get("deltas", [])) + len(STATUS_REGS)
                   for g in groups)
    res = {
        "metrics": {"board_stream_bytes": stream_bytes, "board_decode_cases": decode_cases,
                    "board_groups": len(groups), "board_accesses_per_run": accesses,
                    "ref_crosscheck_cases": n_x, "ref_crosscheck_mismatches": len(bad),
                    "stream_illegal_k": kerr_total},
        "units": {"board_stream_bytes": "bytes", "board_decode_cases": "cases", "board_groups": "groups",
                  "board_accesses_per_run": "accesses", "ref_crosscheck_cases": "items",
                  "ref_crosscheck_mismatches": "items", "stream_illegal_k": "bytes"},
        "design": {
            "mode": ("verify：给定向量文件与重新生成的逐字节相同，board_stream_bytes / board_decode_cases 从该文件数出"
                     if mode == "verify" else "make：离线生成，计数在生成时数出"),
            "what": "核对 enc8b10b 板测向量 tests/board_vectors.json；期望值来自 tests/ref8b10b.py（IEEE 802.3 第 36 条表 36-1/36-2、"
                    "36.2.4.4），经 tests/enc8b10b_model.py（spec §3-§5 的寄存器级模型）按板上访问顺序重放得出",
            "groups": "1563 个环回组 loop_0000..loop_1562；32 个解码组 dec_m_00..15（RD-）、dec_p_00..15（RD+）",
            "loop_group": "写 RD←0x300|rd|rd<<1（两侧设为参考模型在该处的 RD）、CLEAR←0xF、64 个 TX_BYTE（接续同一条随机流，"
                          f"种子 {STREAM_SEED:#x}，约 10% 合法 K、约 1% 非法 K）；读 ID、ID（让读离最后一次写 >= 2 拍）、STATUS（LEVEL=64）、64 个 POP（每项逐位）、"
                          "CNT_CERR/CNT_DERR/CNT_KERR（组初清过，即本组增量）、RD；deltas TOTAL=+64",
            "dec_group": "写 RD←0x300、CLEAR←0xF，再 64 个用例，每个用例 RD←0x200|rd<<1（只设解码器）+ RX_CODE←码组；"
                         "码组 64*g..64*g+63；读 ID、ID、STATUS、64 个 POP、三个计数器、RD；deltas TOTAL=+64",
            "board_stream_bytes": "环回组里 TX_BYTE 写的个数之和；每个都有同组的一次 POP 读按码表逐位比对（生成时逐项核对），"
                                  "1563 x 64 = 100,032",
            "board_decode_cases": "解码组里 (RD 写, RX_CODE 写) 用例个数之和，每个有同组的一次 POP 读逐位比对；"
                                  "并核对 1024 码组 x {RD-, RD+} 的 2048 个组合各出现恰好一次",
            "pacing": "每组写完后先读两次 ID（0x454e433842313042，无副作用），再读 STATUS/POP/计数器/RD：第一次读结果离最后一次写至少 3 拍 >= L=2（spec §3 规则 5）；生成时按访问间隔 0、1、4、16 拍各用寄存器模型重放全部组，每个期望值都相同才写出",
            "can_fail": "每组至少一个读的期望不为 0、不为全 1、不等于该索引在组前最后一次读到的值（含组后 status 读）",
            "crosscheck": "ref8b10b 与 tests/ip_code8b10b.py（ip:vulcan/ip/codec_8b10b/tests/code8b10b.py 原样拷贝）逐项比对："
                          "268 字符 x 2 RD 的码组与 RD、244 非法 K x 2 RD、1024 码组 x 2 RD 的解码",
            "runs": 3, "status": STATUS_REGS,
        },
    }
    with open(results_path, "w") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
