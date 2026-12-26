"""PackBits 测试数据的生成（spec §7 的类别），仿真测试和板测生成器共用。所有生成都用传入的 random.Random。"""
import pb_ref as ref

BOUNDARY_LENGTHS = [0, 1, 2, 3, 4, 126, 127, 128, 129, 130, 131, 132, 255, 256, 257, 258,
                    383, 384, 385, 1024, 4094, 4095, 4096]
RUN_EDGES = [1, 2, 3, 4, 126, 127, 128, 129, 130, 131, 132, 255, 256, 257, 258, 259, 300]


# ---------------------------------------------------------------- 原数据的类别
def all_same(rng, L):
    return bytes([rng.randrange(256)]) * L


def all_diff(rng, L):
    """相邻两个字节都不同（编码结果全是字面段）。"""
    out = bytearray()
    prev = None
    for _ in range(L):
        b = rng.randrange(256)
        while b == prev:
            b = rng.randrange(256)
        out.append(b)
        prev = b
    return bytes(out)


def all_distinct(rng, L):
    """两两不同（0..255 的一个排列取前 L 个），L ≤ 256。"""
    assert L <= 256
    p = list(range(256))
    rng.shuffle(p)
    return bytes(p[:L])


def mixed_runs(rng, L, alphabet=None):
    """长短游程混合：游程长度 1..300，带 1、2、3、127..131、256 这类边界；相邻游程字节不同。"""
    out = bytearray()
    prev = None
    syms = alphabet or list(range(256))
    while len(out) < L:
        k = rng.random()
        if k < 0.30:
            r = rng.choice(RUN_EDGES)
        elif k < 0.65:
            r = rng.randint(1, 4)
        elif k < 0.85:
            r = rng.randint(1, 20)
        else:
            r = rng.randint(1, 300)
        b = rng.choice(syms)
        if len(syms) > 1:
            while b == prev:
                b = rng.choice(syms)
        out += bytes([b]) * r
        prev = b
    return bytes(out[:L])


def lit_boundary(rng, L):
    """专打字面段 128 切断：随机长度（含 125..128）的相邻不同段后接 2 或 3 个相同字节，再重复。"""
    out = bytearray()
    while len(out) < L:
        n = rng.choice([125, 126, 127, 128, 129, rng.randint(1, 130)])
        seg = all_diff(rng, n)
        if out and seg and seg[0] == out[-1]:
            seg = bytes([(seg[0] + 1) & 0xFF]) + seg[1:]
        out += seg
        r = rng.choice([2, 2, 3, 1, 4])
        b = rng.randrange(256)
        while out and b == out[-1]:
            b = rng.randrange(256)
        out += bytes([b]) * r
    return bytes(out[:L])


def random_uniform(rng, L):
    return bytes(rng.randrange(256) for _ in range(L))


def random_small(rng, L):
    k = rng.choice([2, 3, 4])
    syms = rng.sample(range(256), k)
    return bytes(rng.choice(syms) for _ in range(L))


CLASSES = {
    "same": all_same,
    "diff": all_diff,
    "mixed": mixed_runs,
    "litb": lit_boundary,
    "rand": random_uniform,
    "small": random_small,
}


def rand_len(rng, max_len=4096):
    k = rng.random()
    if k < 0.15:
        return rng.choice([x for x in BOUNDARY_LENGTHS if x <= max_len])
    if k < 0.55:
        return rng.randint(0, 300)
    if k < 0.85:
        return rng.randint(0, 1500)
    return rng.randint(0, max_len)


def segments(rng, n, max_len=4096):
    """n 段原数据，(name, class, data)。先放固定向量和每类 × 每个边界长度，再随机补足。"""
    segs = []
    for vid, inp, _ in ref.ENC_VECTORS:
        segs.append((vid, "fixed", inp))
    for L in BOUNDARY_LENGTHS:
        for cls in ("same", "diff", "mixed", "rand"):
            segs.append((f"{cls}_L{L}", cls, CLASSES[cls](rng, L)))
        if L <= 256:
            segs.append((f"distinct_L{L}", "distinct", all_distinct(rng, L)))
    names = list(CLASSES)
    i = 0
    while len(segs) < n:
        cls = names[i % len(names)]
        i += 1
        L = rand_len(rng, max_len)
        segs.append((f"{cls}_r{i}", cls, CLASSES[cls](rng, L)))
    return segs[:n] if n >= len(segs) else segs


# ---------------------------------------------------------------- 解码用的合法流
def legal_stream(rng, out_target, skip_p=0.05, max_in=8192):
    """按格式定义随机拼出合法流（字面段 1..128、重复段 2..128、任意位置夹 0x80），
    解出长度 ≤ out_target，流长 ≤ max_in。返回 stream。"""
    s = bytearray()
    o = 0
    while True:
        if rng.random() < skip_p and len(s) < max_in:
            s.append(0x80)
            continue
        room = out_target - o
        if room <= 0:
            break
        if rng.random() < 0.5:
            n = min(room, rng.choice([1, 2, 127, 128, rng.randint(1, 128), rng.randint(1, 8)]))
            if len(s) + 1 + n > max_in:
                break
            s.append(n - 1)
            s += bytes(rng.randrange(256) for _ in range(n))
        else:
            if room < 2:
                n = 1
                if len(s) + 2 > max_in:
                    break
                s.append(0)
                s.append(rng.randrange(256))
            else:
                n = min(room, rng.choice([2, 3, 127, 128, rng.randint(2, 128)]))
                if len(s) + 2 > max_in:
                    break
                s.append((257 - n) % 256)
                s.append(rng.randrange(256))
        o += n
    while rng.random() < skip_p and len(s) < max_in:
        s.append(0x80)
    return bytes(s)


# ---------------------------------------------------------------- 判错用例（ERR）
def ctrl_n(c):
    return c + 1 if c <= 0x7F else 257 - c


def ctrl_need(c):
    return c + 1 if c <= 0x7F else 1


def err_cases(rng):
    """每种控制字节、每种边界位置上的截断和超长用例。返回 [(name, stream, out_max)]（期望由模型给）。"""
    cases = []
    ctrls = [c for c in range(256) if c != 0x80]
    for c in ctrls:
        n, need = ctrl_n(c), ctrl_need(c)
        # 前缀：0 段、1 段、几段完整段（偶尔夹 0x80）
        for pre_kind in ("none", "some"):
            if pre_kind == "none":
                pre = b""
            else:
                pre = legal_stream(rng, rng.randint(1, 300), skip_p=0.1, max_in=600)
            o_pre = len(ref.decode(pre, 4096)[1])
            # 截断：段尾缺 1、缺一半、只剩控制字节（流末尾）
            ks = {0, need - 1, need // 2}
            for k in sorted(x for x in ks if 0 <= x < need):
                body = bytes(rng.randrange(256) for _ in range(k))
                tail = b"\x80" * rng.choice([0, 0, 1]) if k == 0 else b""
                # 0x80 在控制字节之后：作为截断段的数据字节（k>0 时放一个 0x80 进去）
                if k > 0 and rng.random() < 0.3:
                    body = b"\x80" + body[1:]
                cases.append((f"trunc_c{c:02x}_{pre_kind}_k{k}", pre + bytes([c]) + body + tail, 4096))
            # 超长：OUT_MAX 恰等（正常）和差 1（超长），段在流末尾 / 后面还有段
            seg = bytes([c]) + bytes(rng.randrange(256) for _ in range(need))
            after = legal_stream(rng, rng.randint(1, 50), skip_p=0.1, max_in=200)
            o_after = len(ref.decode(after, 4096)[1])
            cases.append((f"over_c{c:02x}_{pre_kind}_m1", pre + seg, o_pre + n - 1))
            cases.append((f"exact_c{c:02x}_{pre_kind}", pre + seg, o_pre + n))
            cases.append((f"over_c{c:02x}_{pre_kind}_next", pre + seg + after, o_pre + n + o_after - 1))
            # 超长先判：既超长又截断
            if need > 1 or True:
                cases.append((f"overtrunc_c{c:02x}_{pre_kind}",
                              pre + bytes([c]) + bytes(rng.randrange(256) for _ in range(max(0, need - 1))),
                              o_pre + n - 1))
        # OUT_MAX = 0：任何产生输出的段都超长
        cases.append((f"om0_c{c:02x}", bytes([c]) + bytes(rng.randrange(256) for _ in range(need)), 0))
    # 0x80 的前后
    cases += [
        ("skip_only_om0", b"\x80" * 7, 0),
        ("skip_end_trunc", b"\x80\x05\x41\x42\x80", 4096),        # 0x80 是截断段的数据字节
        ("skip_as_data_rep", b"\xFF\x80", 4096),                 # 重复 0x80 两次：正常
        ("skip_as_data_lit", b"\x00\x80\x80", 4096),             # 字面 0x80，再跳过一个
        ("skip_before_trunc", b"\x80\x80\xFE", 4096),
        ("skip_before_over", b"\x80\xFE\x41\x80", 2),
        ("skip_after_exact", b"\xFE\x41\x80\x80", 3),
        ("skip_after_over_om0", b"\x80\x80\x00\x41\x80", 0),
    ]
    # OUT_MAX 4096 恰好写满后再来一段（超长），以及恰好写满（正常）
    full = b"\x81\x41" * 32
    cases.append(("full4096_exact", full, 4096))
    cases.append(("full4096_plus1", full + b"\x00\x42", 4096))
    cases.append(("full4096_plus_trunc", full + b"\x00", 4096))       # 超长先判
    cases.append(("full4095_plus2", b"\x81\x41" * 31 + b"\x82\x41" + b"\x01\x42\x43", 4096))
    # 流末尾截断、在 8192 字节输入的最末尾
    big = b"\x80" * 8190 + b"\x05\x41"
    cases.append(("trunc_at_8192", big, 4096))
    big2 = b"\x80" * 8191 + b"\xFF"
    cases.append(("trunc_rep_at_8192", big2, 4096))
    return cases


def fuzz_err_case(rng):
    """随机流（可能合法、截断或超长），随机 OUT_MAX。"""
    s = bytearray(legal_stream(rng, rng.randint(0, 600), skip_p=0.08, max_in=1200))
    k = rng.random()
    if k < 0.4 and s:
        s = s[:rng.randint(0, len(s) - 1)]                  # 任意位置截断
    elif k < 0.6:
        s += bytes(rng.randrange(256) for _ in range(rng.randint(0, 5)))
    o = len(ref.decode(bytes(s), 1 << 20)[1])
    om = rng.choice([o, max(0, o - 1), max(0, o - rng.randint(1, 200)), o + rng.randint(0, 100),
                     rng.randint(0, 4096)])
    return bytes(s), min(om, 4096)
