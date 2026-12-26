"""xtea 的 cocotb 测试（顶层 xtea，softreg 端口），只经端口驱动。依据合同与 spec/architecture.md 第 3、4、6 节。

test_kat                 KAT：spec/kat.json 的 10 组公开向量各加密一次、解密一次。
test_status              STATUS：spec 6.1 列出的全部寄存器/时序行为，测出 N（METRICS["op_cycles"]）。
test_func                FUNC：边界类输入 + 10,000 对固定种子随机，METRICS["ops_checked"]（唯一记这个指标的测试）。
test_vectors_provenance  （不以要求命名）重算并核对 tests/board_vectors.json 的每一组，并经 DUT 跑其中 1,000+ 组。

总线时序见 xtea_bus.py：每个周期都检查 reg_rvalid（读应答固定 1 拍、只一拍、无多余应答）。
所有等 DONE 的轮询上限 200 拍（xtea_bus.POLL_LIMIT）。
"""
import hashlib
import json
import os
import random
import sys

import cocotb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import xtea_ref as ref  # noqa: E402  （import 时用 spec/kat.json 自检）
import gen_board_vectors as gen  # noqa: E402
from xtea_bus import (Bus, KEY_HI, KEY_LO, DATA_IN, CTRL, STATUS, RESULT,  # noqa: E402
                      ST_BUSY, ST_DONE, M64)

READS = ["spec/kat.json"]
METRICS = {}

NAME = {KEY_HI: "KEY_HI", KEY_LO: "KEY_LO", DATA_IN: "DATA_IN", CTRL: "CTRL", STATUS: "STATUS", RESULT: "RESULT"}


def hx(v):
    return f"{v:#018x}"


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_kat(dut):
    """10 组 libtomcrypt 公开向量：加密明文得密文，解密密文得明文，逐位比对。"""
    bus = Bus(dut)
    await bus.start()
    await bus.reset(3)
    for v in ref.KAT:
        for mode, din, want in ((0, v["plain"], v["cipher"]), (1, v["cipher"], v["plain"])):
            what = f"KAT{v['id']} {'解密' if mode else '加密'}"
            got, n = await bus.op(v["key_hi"], v["key_lo"], din, mode, what)
            assert got == want, (f"{what}：KEY_HI={hx(v['key_hi'])} KEY_LO={hx(v['key_lo'])} DATA_IN={hx(din)}，"
                                 f"RESULT 得 {hx(got)}，向量为 {hx(want)}（沿 {bus.edge - 1}）")
            dut._log.info(f"{what}: RESULT {hx(got)} ok, N={n}")


# ---------------------------------------------------------------------------------------------
async def track(bus, t0, K, actions):
    """从 t0+1 到 t0+K 每拍一次访问：actions[k] = ('w', addr, data) 或 ('r', addr)，缺省读 STATUS。
    返回 {k: (addr, value)}（只含读）。"""
    out = {}
    for k in range(1, K + 1):
        assert bus.edge == t0 + k, f"内部：track 沿号 {bus.edge} ≠ t0+{k}"
        a = actions.get(k, ("r", STATUS))
        if a[0] == "w":
            await bus.write(a[1], a[2])
        else:
            _, v = await bus.read(a[1])
            out[k] = (a[1], v)
    return out


def check_status_trace(out, t0, n, what):
    """运算未被打断时：t0+k 采样的 STATUS 读，k<n 应为 0x1，k≥n 应为 0x2。"""
    for k, (a, v) in sorted(out.items()):
        if a != STATUS:
            continue
        want = ST_BUSY if k < n else ST_DONE
        assert v == want, (f"{what}：沿 {t0 + k}（t0+{k}）读 STATUS 得 {v:#x}，应为 {want:#x}"
                           f"（N={n}：t0+1..t0+{n - 1} 为 BUSY，t0+{n} 起 DONE）")


@cocotb.test()
async def test_status(dut):
    """STATUS 及寄存器表的全部行为（spec 6.1 列表），常数检查与改变状态的检查在同一测试里。"""
    bus = Bus(dut)
    await bus.start()
    rng = random.Random(0x58544541_57A7)
    rnd = lambda: rng.getrandbits(64)  # noqa: E731

    # ---- 1. 复位：复位沿上的读不应答（bus 每拍检查），复位最后一沿上的写（KEY_HI、CTRL 启动）被忽略
    await bus.step(rst_n=0)
    await bus.step(rst_n=0, read=1, addr=STATUS)
    await bus.step(rst_n=0, read=1, addr=KEY_HI)
    await bus.step(rst_n=0, write=1, addr=KEY_HI, wdata=0x0123456789ABCDEF)
    await bus.step(rst_n=0, write=1, addr=CTRL, wdata=0x1)
    for a in range(6):
        await bus.expect(a, 0, f"复位后 {NAME[a]}（复位值 0；复位沿上的写应被忽略）")
    for _ in range(5):
        await bus.expect(STATUS, 0, "复位后 STATUS（复位沿上的 CTRL START 写不应启动）")
    for a in (6, 7, 0x3FFFF, 0x10000, 0x20004, 0x10003):
        await bus.expect(a, 0, f"复位后未用索引 {a:#x}")

    # ---- 2. 读写寄存器读回；CTRL 读出 0；START=0 的写什么都不做（空闲时）
    kh, kl, d = rnd(), rnd(), rnd()
    await bus.write(KEY_HI, kh)
    await bus.write(KEY_LO, kl)
    await bus.write(DATA_IN, d)
    await bus.expect(KEY_HI, kh, "KEY_HI 读回")
    await bus.expect(KEY_LO, kl, "KEY_LO 读回")
    await bus.expect(DATA_IN, d, "DATA_IN 读回")
    for c in (0x0, 0x2, M64 ^ 1):
        await bus.write(CTRL, c)
        await bus.expect(CTRL, 0, f"写 CTRL={c:#x} 之后读 CTRL（只写，读出 0）")
    for i in range(60):
        await bus.expect(STATUS, 0, f"START=0 的 CTRL 写之后第 {i} 次读 STATUS（不应启动）")
        await bus.expect(RESULT, 0, f"START=0 的 CTRL 写之后读 RESULT")

    # ---- 3. 第一次运算：每拍轮询，测出 N；N ≤ 100；完成后 DONE/RESULT 保持
    want1 = ref.encrypt(kh, kl, d)
    t0 = await bus.write(CTRL, 0x1)
    n = await bus.wait_done(t0, "第 1 次运算（加密）")
    assert 2 <= n <= 100, f"N={n}，spec 4.5 要求 N ≤ 100（且 t0+1 读到 BUSY，故 N ≥ 2）"
    dut._log.info(f"测得 N = {n}")
    METRICS["op_cycles"] = n
    await bus.expect(RESULT, want1, "第 1 次运算完成后 RESULT（加密结果）")
    for _ in range(20):
        await bus.expect(STATUS, ST_DONE, "完成后 STATUS 应保持 0x2")
        await bus.expect(RESULT, want1, "完成后 RESULT 应保持")

    # ---- 4. 运算期间 RESULT 保持旧值，在 DONE 出现的同一沿换成新值（每拍读 RESULT）
    kh2, kl2, d2 = rnd(), rnd(), rnd()
    want2 = ref.decrypt(kh2, kl2, d2)
    assert want2 != want1
    t0 = await bus.start_op(kh2, kl2, d2, 1)
    out = await track(bus, t0, n + 3, {k: ("r", RESULT) for k in range(1, n + 4)})
    for k, (_, v) in out.items():
        want = want1 if k < n else want2
        assert v == want, (f"第 2 次运算（解密）：沿 {t0 + k}（t0+{k}）读 RESULT 得 {hx(v)}，应为 {hx(want)}"
                           f"（k<N={n} 时保持上一次结果 {hx(want1)}，k≥N 为本次 {hx(want2)}）")
    await bus.expect(STATUS, ST_DONE, "第 2 次运算后 STATUS")
    res = want2

    # ---- 5. N 固定：加密/解密、全 0/全 1/随机输入，以及 200 次随机运算，N 都相同
    fixed_cases = [(0, 0, 0, 0), (0, 0, 0, 1), (M64, M64, M64, 0), (M64, M64, M64, 1),
                   (M64, 0, 0x8000000000000000, 0), (0, M64, 1, 1)]
    for i in range(200):
        fixed_cases.append((rnd(), rnd(), rnd(), i & 1))
    for i, (a, b, c, m) in enumerate(fixed_cases):
        what = f"N 固定第 {i} 次（{'解密' if m else '加密'} KEY={hx(a)},{hx(b)} DATA={hx(c)}）"
        got, _ = await bus.op(a, b, c, m, what, n_expect=n)
        want = ref.xtea(a, b, c, m)
        assert got == want, f"{what}：RESULT 得 {hx(got)}，应为 {hx(want)}"
        res = got

    # ---- 6. 忙时 START 被忽略（运算中段与完成沿 t0+N-1 上），运算中改 KEY/DATA 不影响本次，
    #         START=0 的写不影响本次；这些写本身生效（读回新值）；不排队；被忽略的 MODE 不记
    assert n >= 26, f"N={n} 太小，本测试的忙时写排布需要 N ≥ 26"
    kA, lA, dA = rnd(), rnd(), rnd()
    wantA = ref.encrypt(kA, lA, dA)
    kB, lB, dB = rnd(), rnd(), rnd()
    t0 = await bus.start_op(kA, lA, dA, 0)
    acts = {1: ("w", KEY_HI, kB), 2: ("w", KEY_LO, lB), 3: ("w", DATA_IN, dB),
            5: ("w", CTRL, 0x3), 9: ("w", CTRL, 0x1), 13: ("w", CTRL, 0x0), 17: ("w", CTRL, 0x2),
            21: ("w", CTRL, M64), n - 1: ("w", CTRL, 0x3)}
    out = await track(bus, t0, 2 * n + 10, acts)
    check_status_trace(out, t0, n, "忙时 START/改 KEY、DATA（完成沿 t0+N-1 上也写了 START）")
    await bus.expect(RESULT, wantA, f"忙时改写与 START 被忽略后，RESULT 应为原运算的加密结果")
    await bus.expect(KEY_HI, kB, "运算中写入的 KEY_HI 应读回新值")
    await bus.expect(KEY_LO, lB, "运算中写入的 KEY_LO 应读回新值")
    await bus.expect(DATA_IN, dB, "运算中写入的 DATA_IN 应读回新值")
    # 被忽略的写 MODE=1；下一次 CTRL=0x1 必须加密，且用运算中写入的新值
    wantB = ref.encrypt(kB, lB, dB)
    t0 = await bus.write(CTRL, 0x1)
    await bus.wait_done(t0, "忙时被忽略的 START 之后再启动（CTRL=0x1）", n_expect=n)
    await bus.expect(RESULT, wantB, "CTRL=0x1 应加密（MODE 取自同一次写，忙时被忽略的 MODE=1 不记）")
    res = wantB

    # ---- 7. 完成后的下一沿 t0+N（= t0+L+1）立刻再启动被接受；新运算期间 RESULT 保持上一次结果
    kC, lC, dC = rnd(), rnd(), rnd()
    kD, lD, dD = rnd(), rnd(), rnd()
    wantC, wantD = ref.encrypt(kC, lC, dC), ref.decrypt(kD, lD, dD)
    t0 = await bus.start_op(kC, lC, dC, 0)
    out = await track(bus, t0, n, {2: ("w", KEY_HI, kD), 3: ("w", KEY_LO, lD), 4: ("w", DATA_IN, dD),
                                   n: ("w", CTRL, 0x3)})
    check_status_trace(out, t0, n, "运算 C（随后在 t0+N 再启动）")
    t1 = t0 + n
    out = await track(bus, t1, n + 4, {k: ("r", RESULT) for k in range(1, n + 5, 2)})
    check_status_trace(out, t1, n, "t0+N 上再启动的运算 D（解密）")
    for k, (a, v) in out.items():
        if a == RESULT:
            want = wantC if k < n else wantD
            assert v == want, (f"运算 D：沿 {t1 + k}（t1+{k}）读 RESULT 得 {hx(v)}，应为 {hx(want)}"
                               f"（D 运算期间保持 C 的结果 {hx(wantC)}）")
    res = wantD

    # ---- 8. START=0 的写（空闲时、忙时）不做事；MODE 取自同一次写
    for c in (0x2, 0x0, M64 ^ 1, 0x2):
        await bus.write(CTRL, c)
    for i in range(60):
        await bus.expect(STATUS, ST_DONE, f"DONE 后写 START=0 的 CTRL，第 {i} 次读 STATUS 应保持 0x2")
        await bus.expect(RESULT, res, "DONE 后写 START=0 的 CTRL，RESULT 应保持")
    # 上次被接受的是解密（0x3），刚才的写 MODE=1；现在 0x1 必须加密（DATA_IN 仍为 dD，KEY 为 kD、lD）
    wantE = ref.encrypt(kD, lD, dD)
    t0 = await bus.write(CTRL, 0x1)
    out = await track(bus, t0, n + 2, {3: ("w", CTRL, 0x0), 7: ("w", CTRL, 0x2), 11: ("w", CTRL, M64 ^ 1)})
    check_status_trace(out, t0, n, "运算中写 START=0 的 CTRL")
    await bus.expect(RESULT, wantE, "CTRL=0x1（上一次为解密，中途 START=0 写带 MODE=1）应加密")
    res = wantE

    # ---- 9. CTRL 高位忽略：只看 bit0 START、bit1 MODE
    for c in (M64 ^ 2, M64, 0xA5A5A5A5A5A5A5A5, 0x5A5A5A5A5A5A5A5B, 0x8000000000000001, 0xFFFFFFFC00000003):
        m = (c >> 1) & 1
        a, b, x = rnd(), rnd(), rnd()
        await bus.write(KEY_HI, a)
        await bus.write(KEY_LO, b)
        await bus.write(DATA_IN, x)
        t0 = await bus.write(CTRL, c)
        await bus.wait_done(t0, f"CTRL={c:#018x}", n_expect=n)
        want = ref.xtea(a, b, x, m)
        await bus.expect(RESULT, want, f"CTRL={c:#018x}（START=1，MODE={m}，高位应忽略）的 RESULT")
        await bus.expect(CTRL, 0, f"写 CTRL={c:#018x} 后读 CTRL")
        res = want
    kF, lF, dF = a, b, x

    # ---- 10. 写只读寄存器（STATUS、RESULT）和未用索引（含 18 位高位别名）被忽略
    idx = [4, 5, 6, 7, 8, 0x3FFFF, 0x3FFF8, 0x3FFFB]
    idx += [(1 << j) | k for j in range(3, 18) for k in range(6)]
    for i, a in enumerate(idx):
        if a == STATUS:
            datas = [0x0, 0x1, M64]
        elif (a & 0x7) == 3 or a == 0x3FFFF:
            datas = [0x1, 0x3, M64]   # CTRL 别名：带 START 的写
        else:
            datas = [rnd(), M64, 0]
        for dv in datas:
            await bus.write(a, dv)
            await bus.expect(STATUS, ST_DONE, f"写索引 {a:#x}={dv:#x} 之后 STATUS 应保持 0x2（写应被忽略，不应启动）")
    await bus.expect(KEY_HI, kF, "写只读/未用索引后 KEY_HI 应不变")
    await bus.expect(KEY_LO, lF, "写只读/未用索引后 KEY_LO 应不变")
    await bus.expect(DATA_IN, dF, "写只读/未用索引后 DATA_IN 应不变")
    await bus.expect(RESULT, res, "写 RESULT/未用索引后 RESULT 应不变")
    await bus.expect(CTRL, 0, "CTRL 读出 0")

    # ---- 11. 18 位全译码：2^18 个索引逐个读，0..5 为寄存器值，其余读 0（寄存器都非 0，别名会读出非 0）
    regmap = {KEY_HI: kF, KEY_LO: lF, DATA_IN: dF, CTRL: 0, STATUS: ST_DONE, RESULT: res}
    assert all(regmap[r] != 0 for r in (KEY_HI, KEY_LO, DATA_IN, RESULT))
    bad = []
    for a in range(1 << 18):
        e, v = await bus.read(a)
        want = regmap.get(a, 0)
        if v != want:
            bad.append((e, a, v, want))
            if len(bad) >= 8:
                break
    assert not bad, "地址扫描读错（沿, 索引, 得, 应为）：" + "; ".join(
        f"沿 {e} 索引 {a:#07x} 得 {hx(v)} 应为 {hx(w)}" for e, a, v, w in bad)

    # ---- 12. 运算中复位：运算作废，寄存器清 0，之后不会冒出 DONE；复位后能正常运算
    t0 = await bus.start_op(rnd(), rnd(), rnd(), 0)
    out = await track(bus, t0, 10, {})
    check_status_trace(out, t0, n, "复位前的运算")
    await bus.step(rst_n=0, read=1, addr=STATUS)
    await bus.step(rst_n=0)
    await bus.step(rst_n=0, write=1, addr=DATA_IN, wdata=0x1111222233334444)
    for a in range(6):
        await bus.expect(a, 0, f"运算中复位后 {NAME[a]}")
    for i in range(2 * n):
        await bus.expect(STATUS, 0, f"运算中复位后第 {i} 次读 STATUS（运算应作废，不应出现 BUSY/DONE）")
    await bus.expect(RESULT, 0, "运算中复位后 RESULT（不应写入作废运算的结果）")
    a, b, x = rnd(), rnd(), rnd()
    got, _ = await bus.op(a, b, x, 1, "复位后的运算（解密）", n_expect=n)
    assert got == ref.decrypt(a, b, x), f"复位后的解密 RESULT 得 {hx(got)}，应为 {hx(ref.decrypt(a, b, x))}"


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_func(dut):
    """FUNC：边界类输入（全 0、全 1、单比特置 1 的密钥和分组）加密、解密各比对参考模型；
    10,000 对固定种子随机：加密比对参考模型，再（只换 DATA_IN、密钥寄存器保持）解密该密文读回原明文。"""
    bus = Bus(dut)
    await bus.start()
    await bus.reset(3)
    rng = random.Random(0x58544541_F00C)
    ops = 0
    ns = set()

    blocks = [0, M64, 0x5555555555555555, 0xAAAAAAAAAAAAAAAA] + [1 << i for i in range(64)]
    cases = []
    for kh, kl in ((0, 0), (M64, M64)):
        for b in blocks:
            cases.append((kh, kl, b))
    for i in range(128):
        kh, kl = (1 << (i - 64), 0) if i >= 64 else (0, 1 << i)
        for b in (0, M64, rng.getrandbits(64)):
            cases.append((kh, kl, b))
    for kh, kl in ((0x5555555555555555, 0x5555555555555555), (0xAAAAAAAAAAAAAAAA, 0xAAAAAAAAAAAAAAAA)):
        for b in (0, M64):
            cases.append((kh, kl, b))

    for ci, (kh, kl, b) in enumerate(cases):
        for mode in (0, 1):
            what = f"边界第 {ci} 例 {'解密' if mode else '加密'} KEY_HI={hx(kh)} KEY_LO={hx(kl)} DATA_IN={hx(b)}"
            got, nn = await bus.op(kh, kl, b, mode, what)
            want = ref.xtea(kh, kl, b, mode)
            assert got == want, f"{what}：RESULT 得 {hx(got)}，参考模型为 {hx(want)}（沿 {bus.edge - 1}）"
            ops += 1
            ns.add(nn)
    n_boundary = ops

    for i in range(10_000):
        kh, kl, p = rng.getrandbits(64), rng.getrandbits(64), rng.getrandbits(64)
        c = ref.encrypt(kh, kl, p)
        order = [(KEY_HI, kh), (KEY_LO, kl), (DATA_IN, p)]
        rng.shuffle(order)
        for a, v in order:
            await bus.write(a, v)
        what = f"随机第 {i} 对 加密 KEY_HI={hx(kh)} KEY_LO={hx(kl)} 明文={hx(p)}"
        t0 = await bus.write(CTRL, 0x1)
        ns.add(await bus.wait_done(t0, what))
        _, got = await bus.read(RESULT)
        assert got == c, f"{what}：RESULT 得 {hx(got)}，参考模型密文 {hx(c)}（沿 {bus.edge - 1}）"
        ops += 1
        what = f"随机第 {i} 对 解密 KEY_HI={hx(kh)} KEY_LO={hx(kl)} 密文={hx(c)}"
        await bus.write(DATA_IN, c)
        t0 = await bus.write(CTRL, 0x3)
        ns.add(await bus.wait_done(t0, what))
        _, got = await bus.read(RESULT)
        assert got == p, f"{what}：RESULT 得 {hx(got)}，应读回原明文 {hx(p)}（沿 {bus.edge - 1}）"
        ops += 1

    dut._log.info(f"FUNC：边界 {n_boundary} 次 + 随机 {ops - n_boundary} 次 = {ops} 次运算全对；N 取值 {sorted(ns)}")
    assert ops >= 20_000, f"核对的运算数 {ops} < 20,000"
    METRICS["ops_checked"] = ops


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_vectors_provenance(dut):
    """板测向量的来源：重算 tests/board_vectors.json 每一组的期望并核对结构和相邻规则（gen_board_vectors.check_vectors），
    再经 DUT 端口按组跑前 1,000 组、全部 20 个公开向量组和最后 50 组（板上靠访问间隔等 DONE，这里改为轮询 STATUS，
    上限 200 拍；组内的 DATA_IN、KEY_HI 读和 RESULT 读照文件期望比对）。不记 ops_checked。"""
    path = os.path.join(HERE, "board_vectors.json")
    with open(path, "rb") as f:
        raw = f.read()
    dut._log.info(f"board_vectors.json sha256 {hashlib.sha256(raw).hexdigest()}，{len(raw)} 字节")
    rows, summary = gen.check_vectors(json.loads(raw))
    dut._log.info(f"整份文件核对通过：{summary}")

    sel = set(range(1000)) | {i for i, r in enumerate(rows) if "_KAT_" in r[0]} | set(range(len(rows) - 50, len(rows)))
    bus = Bus(dut)
    await bus.start()
    await bus.reset(3)
    prev = 0
    for i in sorted(sel):
        gid, kh, kl, d, mode, exp = rows[i]
        await bus.write(KEY_HI, kh)
        await bus.write(KEY_LO, kl)
        await bus.write(DATA_IN, d)
        t0 = await bus.write(CTRL, 0x3 if mode else 0x1)
        await bus.expect(DATA_IN, d, f"第 {i} 组 {gid} 读 DATA_IN")
        await bus.expect(KEY_HI, kh, f"第 {i} 组 {gid} 读 KEY_HI")
        await bus.wait_done(t0, f"第 {i} 组 {gid}")
        _, got = await bus.read(RESULT)
        assert got == exp, f"第 {i} 组 {gid}：RESULT 得 {hx(got)}，向量期望 {hx(exp)}（上一组 RESULT {hx(prev)}）"
        prev = got
    assert len(sel) >= 1000, f"经 DUT 跑的组数 {len(sel)} < 1,000"
    dut._log.info(f"经 DUT 跑了 {len(sel)} 组，全部与向量期望相同")
