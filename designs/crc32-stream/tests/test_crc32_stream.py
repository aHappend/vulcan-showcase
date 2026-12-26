"""crc32_stream 的需求测试（Verifier）。只经端口；期望值来自 zlib.crc32 与帧长（spec/architecture.md）。

测试与需求同名：test_regs (REGS)、test_last_bytes (LAST_BYTES)、test_mid_frame (MID_FRAME)、
test_reset (RESET)、test_b2b (B2B)、test_func_frames (FUNC_FRAMES)。
每个测试都经 crc_bus.Bus：全 0 空设计读超时失败，全 1 空设计第一拍就是多余 reg_rvalid 失败。
"""
import random
import zlib

import cocotb

from crc_bus import (COUNT, CRC, DATA, IDLE, LAST_BYTES, M64, R, RST, RW, START, Bus, W,
                     frame_writes, idles, word_from)

TOP = "crc32_stream"
METRICS = {}


def crc_of(b):
    return zlib.crc32(bytes(b))


def reads(label, crc=None, count=None, order="cc", gap=0):
    """读 CRC 与 COUNT（可带独立期望值），gap 为两读之间的空拍。"""
    a = R(CRC, label + " CRC", crc)
    b = R(COUNT, label + " COUNT", count)
    first, second = (a, b) if order == "cc" else (b, a)
    return [first] + idles(gap) + [second]


def low(word, n):
    return word.to_bytes(8, "little")[:n]


def rand_word():
    k = random.random()
    if k < 0.05:
        return 0
    if k < 0.10:
        return M64
    return random.getrandbits(64)


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_regs(dut):
    """REGS：§2 映射、R-1、R-3（恰好 2 拍）、R-5、R-6、R-7、R-11；写 CRC/COUNT/未定义不改状态；只写/未定义读 0。"""
    bus = Bus(dut, strict=True, name="regs")
    await bus.start()

    # 复位值
    await bus.run(idles(2) + reads("after reset", 0, 0))
    await bus.drain()

    # 造一个非零状态，并留下待用 p=3
    frame = bytearray()
    ops = [W(START, random.getrandbits(64))]
    for _ in range(5):
        w = random.getrandbits(64)
        frame += low(w, 8)
        ops.append(W(DATA, w))
    ops.append(W(LAST_BYTES, 3))
    await bus.run(ops + idles(1) + reads("nonzero state", crc_of(frame), len(frame)))

    # 只写寄存器与未定义编号读 0（含只做部分译码时会别名到 CRC/COUNT 的编号）
    undef = [0, 1, 2, 5, 6, 7, 8, 0x1F, 0x3FFFF, 0x3FFFB, 0x3FFFC]
    for k in range(3, 18):
        undef += [(1 << k) | 3, (1 << k) | 4]
    undef += [random.randint(5, 0x3FFFF) for _ in range(20)]
    ops = []
    for a in undef:
        ops.append(R(a, f"write-only/undefined {a:#x}", 0))
        ops += idles(random.randint(0, 2))
    await bus.run(ops)
    await bus.run(reads("after undef reads", crc_of(frame), len(frame)))

    # 写 CRC、COUNT、未定义编号（含 START/DATA/LAST_BYTES 的部分译码别名）不改变任何状态
    waddrs = [CRC, COUNT, 5, 6, 7, 0x3FFFF, 0x3FFF8, 0x3FFF9, 0x3FFFA]
    for k in range(3, 18):
        waddrs += [(1 << k) | 0, (1 << k) | 1, (1 << k) | 2]
    waddrs += [random.randint(5, 0x3FFFF) for _ in range(20)]
    ops = []
    for a in waddrs:
        v = 5 if (a & 7) == 2 else random.getrandbits(64)
        ops.append(W(a, v, f"no-effect write {a:#x}"))
        if random.random() < 0.3:
            ops.append(R(random.choice([CRC, COUNT]), f"after no-effect write {a:#x}"))
    await bus.run(ops)
    await bus.run(reads("after no-effect writes", crc_of(frame), len(frame)))
    # p 仍是 3：下一个 DATA 只吸收 3 字节
    w = random.getrandbits(64)
    frame += low(w, 3)
    await bus.run([W(DATA, w, "DATA after no-effect writes (p=3)")] + reads("p kept", crc_of(frame), len(frame)))
    await bus.drain()

    # R-5：读写同沿，地址相同
    w = random.getrandbits(64)
    ops = [RW(START, random.getrandbits(64), "rw START", 0)] + reads("after rw START", 0, 0)
    ops += [RW(DATA, w, "rw DATA", 0)] + reads("after rw DATA", crc_of(low(w, 8)), 8)
    f2 = bytearray(low(w, 8))
    ops += [RW(LAST_BYTES, 3, "rw LAST_BYTES", 0)]
    w2 = random.getrandbits(64)
    f2 += low(w2, 3)
    ops += [W(DATA, w2, "DATA after rw LAST_BYTES=3")] + reads("after rw LB", crc_of(f2), len(f2))
    ops += [RW(CRC, random.getrandbits(64), "rw CRC", crc_of(f2))]
    ops += [RW(COUNT, random.getrandbits(64), "rw COUNT", len(f2))]
    ops += [RW(0x123, random.getrandbits(64), "rw undefined", 0)]
    ops += reads("after rw CRC/COUNT/undef", crc_of(f2), len(f2))
    await bus.run(ops)
    await bus.drain()

    # R-6：连续沿上的读，按序一读一应答
    for b in range(30):
        ops = []
        for _ in range(random.randint(2, 24)):
            a = random.choice([CRC, COUNT, CRC, COUNT, START, DATA, LAST_BYTES, 5, random.getrandbits(18)])
            ops.append(R(a, f"read burst {b}"))
        await bus.run(ops)
        if b % 5 == 0:
            await bus.run([W(DATA, random.getrandbits(64), f"DATA between bursts {b}")])
    await bus.run([R(random.choice([CRC, COUNT]), "continuous reads") for _ in range(100)])
    await bus.drain()

    # R-7：长时间没有读（空闲拍带垃圾地址/数据，以及只有写的拍）不出现 reg_rvalid
    await bus.run(idles(200))
    ops = []
    for _ in range(200):
        a = random.choice([DATA, DATA, CRC, COUNT, 7, 0x3FFFF])
        ops.append(W(a, random.getrandbits(64), "write-only stretch"))
    await bus.run(ops)
    await bus.run(idles(50))

    # R-11：读不改变状态
    snap_crc, snap_cnt = bus.model.crc, bus.model.count
    await bus.run([R(random.choice([CRC, COUNT, START, DATA, LAST_BYTES, 9]), "R-11 reads") for _ in range(50)])
    await bus.run(reads("R-11 after reads", snap_crc, snap_cnt))
    w = random.getrandbits(64)
    await bus.run([W(DATA, w)] + reads("R-11 continue", zlib.crc32(low(w, 8), snap_crc), snap_cnt + 8))
    await bus.finish()

    assert bus.latencies and all(x == 2 for x in bus.latencies), f"latencies seen {sorted(set(bus.latencies))}"
    METRICS["read_latency_cycles"] = 2
    dut._log.info(f"test_regs: {bus.answered} reads answered, all at latency 2; {bus.writes} writes; "
                  f"{bus.edge} edges")


# ---------------------------------------------------------------------------------------------
ILLEGAL = [0, 9, 10, 15, 16, 0xFF, 0x100, 0x103, 0x108, 0x1_0000_0003, 0x0100_0000_0000_0002,
           0x8000_0000_0000_0005, 1 << 63, M64, 0xFFFF_FFFF_0000_0004, 0xFFFF_FFFF_FFFF_FFF8]


@cocotb.test()
async def test_last_bytes(dut):
    """LAST_BYTES：R-9 (a)-(g)。"""
    bus = Bus(dut, name="last_bytes")
    await bus.start()

    # (a) n=1..8 只作用于下一个 DATA；高字节垃圾不参与；随后 p 回到 8，帧继续
    ns = list(range(1, 9)) * 3
    random.shuffle(ns)
    for i, n in enumerate(ns):
        garbage = "ff" if i % 2 else "random"
        w = word_from(bytes(random.getrandbits(8) for _ in range(n)), garbage) if n < 8 else random.getrandbits(64)
        w2 = random.getrandbits(64)
        f = low(w, n)
        ops = [W(START, random.getrandbits(64)), W(LAST_BYTES, n, f"LB={n}"), W(DATA, w, f"DATA after LB={n}")]
        ops += idles(random.randint(0, 2)) + reads(f"(a) n={n} one word", crc_of(f), n)
        ops += [W(DATA, w2, "following DATA (8 bytes)")]
        ops += reads(f"(a) n={n} then 8", crc_of(f + low(w2, 8)), n + 8)
        await bus.run(ops)
    # 用户的例子：START、LB=3、DATA A、DATA B -> COUNT=11
    A, B = random.getrandbits(64), random.getrandbits(64)
    await bus.run([W(START, 0), W(LAST_BYTES, 3), W(DATA, A), W(DATA, B)]
                  + reads("user example COUNT=11", crc_of(low(A, 3) + low(B, 8)), 11))
    # 同一帧中途多次一次性 LB
    for rep in range(10):
        f = bytearray()
        ops = [W(START, random.getrandbits(64))]
        for _ in range(random.randint(1, 12)):
            if random.random() < 0.4:
                n = random.randint(1, 8)
                ops.append(W(LAST_BYTES, n))
            else:
                n = 8
            w = rand_word()
            f += low(w, n)
            ops.append(W(DATA, w))
            if random.random() < 0.3:
                ops += reads(f"(a) mid-frame rep {rep}", crc_of(f), len(f))
        ops += reads(f"(a) multi one-shot rep {rep}", crc_of(f), len(f))
        await bus.run(ops)

    # (b) 连续两次/三次合法写，后写的生效
    for _ in range(20):
        seq = [random.randint(1, 8) for _ in range(random.randint(2, 3))]
        if _ == 0:
            seq = [3, 8]
        if _ == 1:
            seq = [8, 2]
        w = random.getrandbits(64)
        n = seq[-1]
        ops = [W(START, random.getrandbits(64))] + [W(LAST_BYTES, s, f"LB seq {seq}") for s in seq]
        ops += idles(random.randint(0, 1)) + [W(DATA, w, f"DATA after LB {seq}")]
        ops += reads(f"(b) LB seq {seq}", crc_of(low(w, n)), n)
        await bus.run(ops)

    # (c) 合法后非法：保持前一个合法值；非法写不改 CRC/COUNT；从未写过则保持 8
    for v in ILLEGAL:
        n = random.randint(1, 7)
        pre = [random.getrandbits(64) for _ in range(random.randint(0, 3))]
        f = bytearray(b"".join(low(x, 8) for x in pre))
        ops = [W(START, random.getrandbits(64))] + [W(DATA, x) for x in pre]
        ops += [W(LAST_BYTES, n, f"legal LB={n}")] + reads("(c) before illegal", crc_of(f), len(f))
        ops += [W(LAST_BYTES, v, f"illegal LB={v:#x}")] + reads(f"(c) after illegal {v:#x}", crc_of(f), len(f))
        w = random.getrandbits(64)
        f += low(w, n)
        ops += [W(DATA, w, f"DATA after legal {n} + illegal {v:#x}")]
        ops += reads(f"(c) legal {n} kept over illegal {v:#x}", crc_of(f), len(f))
        await bus.run(ops)
        # 从未写过（START 之后）：保持 8
        w = random.getrandbits(64)
        await bus.run([W(START, random.getrandbits(64)), W(LAST_BYTES, v, f"illegal LB={v:#x}")]
                      + reads(f"(c) illegal {v:#x} after START", 0, 0)
                      + [W(DATA, w)] + reads(f"(c) never-written + illegal {v:#x} -> 8", crc_of(low(w, 8)), 8))
        # 用过之后（p 已回到 8）再非法：仍为 8
        w1, w2 = random.getrandbits(64), random.getrandbits(64)
        await bus.run([W(START, 0), W(LAST_BYTES, n), W(DATA, w1), W(LAST_BYTES, v), W(DATA, w2)]
                      + reads(f"(c) consumed {n} then illegal {v:#x} -> 8", crc_of(low(w1, n) + low(w2, 8)), n + 8))

    # (d) 合法写后、DATA 前写 START：p 回到 8
    for n in range(1, 8):
        w0, w = random.getrandbits(64), random.getrandbits(64)
        await bus.run([W(START, 1), W(DATA, w0), W(LAST_BYTES, n), W(START, random.getrandbits(64)),
                       W(DATA, w, f"DATA after LB={n}+START")]
                      + reads(f"(d) LB={n} then START -> 8", crc_of(low(w, 8)), 8))

    # (e) 合法写后、DATA 前复位：p 回到 8
    for n in range(1, 8):
        w0, w = random.getrandbits(64), random.getrandbits(64)
        await bus.run([W(START, 1), W(DATA, w0), W(LAST_BYTES, n)] + idles(random.randint(0, 2))
                      + [RST() for _ in range(random.randint(1, 3))]
                      + reads(f"(e) after reset with LB={n} pending", 0, 0)
                      + [W(DATA, w, f"DATA after LB={n}+reset")]
                      + reads(f"(e) LB={n} then reset -> 8", crc_of(low(w, 8)), 8))

    # (f) LB=8 等同普通 DATA
    w1, w2, w3 = (random.getrandbits(64) for _ in range(3))
    await bus.run([W(START, 0), W(DATA, w1), W(LAST_BYTES, 8), W(DATA, w2), W(LAST_BYTES, 8), W(DATA, w3)]
                  + reads("(f) LB=8", crc_of(low(w1, 8) + low(w2, 8) + low(w3, 8)), 24))

    # (g) 写 LB 本身不改变 CRC、COUNT（零间隔读与隔拍读）
    for n in [1, 4, 7, 8, 3]:
        pre = [random.getrandbits(64) for _ in range(random.randint(0, 4))]
        f = b"".join(low(x, 8) for x in pre)
        await bus.run([W(START, random.getrandbits(64))] + [W(DATA, x) for x in pre]
                      + [W(LAST_BYTES, n)] + reads(f"(g) right after LB={n}", crc_of(f), len(f))
                      + idles(3) + reads(f"(g) later after LB={n}", crc_of(f), len(f), order="nc"))
    await bus.finish()
    dut._log.info(f"test_last_bytes: {bus.answered} reads, {bus.writes} writes, {bus.edge} edges")


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_mid_frame(dut):
    """MID_FRAME：帧中途随时读 CRC/COUNT（R-4、R-11）；START 后读 0/0；帧中途 START 从头开始；R-9(d)；R-10。"""
    bus = Bus(dut, name="mid_frame")
    await bus.start()
    start_vals = [0, M64]
    for fi in range(120):
        sv = start_vals[fi] if fi < 2 else random.getrandbits(64)
        L = random.randint(1, 64) if fi % 2 else random.randint(1, 1024)
        data = random.randbytes(L)
        ops = [W(START, sv, f"frame {fi} START {sv:#x}")]
        # 刚写完 START：CRC=0、COUNT=0（零间隔或隔几拍）
        if fi % 3 == 0:
            ops += reads(f"frame {fi} right after START", 0, 0)
        elif fi % 3 == 1:
            ops += idles(random.randint(1, 4)) + reads(f"frame {fi} after START", 0, 0, order="nc", gap=1)
        restart_at = random.randrange(0, max(1, (L + 7) // 8)) if fi % 4 == 0 else None
        f = bytearray()
        for wi, i in enumerate(range(0, L, 8)):
            if restart_at is not None and wi == restart_at and wi > 0:
                # 帧中途再写 START：帧从头开始，已吸收的字节作废
                ops += [W(START, random.getrandbits(64), f"frame {fi} restart")]
                ops += idles(random.randint(0, 1)) + reads(f"frame {fi} after restart", 0, 0)
                f = bytearray()
            chunk = data[i:i + 8]
            if len(chunk) < 8:
                ops.append(W(LAST_BYTES, len(chunk)))
            ops.append(W(DATA, word_from(chunk)))
            f += chunk
            r = random.random()
            if r < 0.15:
                ops += idles(random.randint(0, 2)) + reads(
                    f"frame {fi} mid after {len(f)} bytes", crc_of(f), len(f),
                    order=random.choice(["cc", "nc"]), gap=random.randint(0, 2))
            elif r < 0.18:
                # R-11：连续多次读不改变状态
                ops += [R(random.choice([CRC, COUNT]), f"frame {fi} repeated read") for _ in range(6)]
        ops += reads(f"frame {fi} end len {len(f)}", crc_of(f), len(f))
        await bus.run(ops)

    # R-9(d)：LAST_BYTES=n 之后、DATA 之前写 START，p 回到 8
    for n in range(1, 8):
        w0, w = random.getrandbits(64), random.getrandbits(64)
        await bus.run([W(START, 7), W(DATA, w0), W(LAST_BYTES, n)] + idles(random.randint(0, 2))
                      + [W(START, random.getrandbits(64))] + reads(f"(d) after LB={n}+START", 0, 0)
                      + [W(DATA, w)] + reads(f"(d) LB={n}+START -> 8", crc_of(low(w, 8)), 8))
    await bus.finish()
    dut._log.info(f"test_mid_frame: {bus.answered} reads, {bus.writes} writes, {bus.edge} edges")


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_reset(dut):
    """RESET：R-8；帧中途复位、读在途时复位、复位期间的读写不被接受、待用 LB 回到 8、复位后帧正确。"""
    bus = Bus(dut, name="reset")
    await bus.start()
    await bus.run(reads("power-on reset", 0, 0))
    for sc in range(40):
        # 一帧进行到中途
        pre = [rand_word() for _ in range(random.randint(1, 40))]
        f = b"".join(low(x, 8) for x in pre)
        ops = [W(START, random.getrandbits(64))] + [W(DATA, x) for x in pre]
        if sc % 2:
            ops.append(W(LAST_BYTES, random.randint(1, 7), "LB pending at reset"))
        ops += reads(f"sc {sc} before reset", crc_of(f), len(f))
        # 复位前的在途读：沿 e-1 的读必须被丢弃；沿 e-3 的读照常应答（不在 e-2 发读，R-8）
        mode = sc % 4
        if mode == 0:
            ops += [R(CRC, f"sc {sc} read at e-1 (dropped)")]
        elif mode == 1:
            ops += [R(COUNT, f"sc {sc} read at e-3"), IDLE(), R(CRC, f"sc {sc} read at e-1 (dropped)")]
        elif mode == 2:
            ops += [W(DATA, random.getrandbits(64), "DATA at e-1")]
        else:
            ops += idles(random.randint(0, 5))
        k = random.randint(1, 5)
        # 复位期间 strobe 为 1 的读写都不被接受
        rst_ops = []
        for j in range(k):
            c = random.random()
            if c < 0.3:
                rst_ops.append(RST(wr=True, addr=DATA))
            elif c < 0.45:
                rst_ops.append(RST(wr=True, addr=LAST_BYTES, data=random.randint(1, 7)))
            elif c < 0.7:
                rst_ops.append(RST(rd=True, addr=random.choice([CRC, COUNT])))
            else:
                rst_ops.append(RST())
        ops += rst_ops
        # 复位释放后的第一个沿即可接受读写
        g = []
        if sc % 3 == 0:
            ops += reads(f"sc {sc} first edges after release", 0, 0)
        elif sc % 3 == 1:
            g = [random.getrandbits(64)]
            ops += [W(DATA, g[0], "DATA at first edge after release (8 bytes)")]
            ops += reads(f"sc {sc} after first DATA", crc_of(low(g[0], 8)), 8)
        else:
            ops += idles(random.randint(1, 3)) + reads(f"sc {sc} after reset", 0, 0, order="nc")
        await bus.run(ops)
        # 复位后不写 START 直接吸收一帧（状态等同刚 START）；或写 START 再来一帧
        L = random.randint(1, 600)
        data = random.randbytes(L)
        if sc % 2 and not g:
            ops = frame_writes(data)
            total = data
        else:
            ops = frame_writes(data)[1:]  # 去掉 START
            total = b"".join(low(x, 8) for x in g) + data
        ops += reads(f"sc {sc} frame after reset len {len(total)}", crc_of(total), len(total))
        await bus.run(ops)
    # 复位沿上 reg_wdata 停在 1..7（像一个 LAST_BYTES 值）：不论 reg_write/reg_addr，复位后 p 仍是 8（R-1、R-8）
    for v in range(1, 8):
        for variant in ("wr_lb", "no_wr", "wr_data", "rd_lb"):
            pre = [random.getrandbits(64) for _ in range(random.randint(0, 3))]
            ops = [W(START, random.getrandbits(64))] + [W(DATA, x) for x in pre]
            k = random.randint(1, 3)
            for _ in range(k):
                if variant == "wr_lb":
                    ops.append(RST(wr=True, addr=LAST_BYTES, data=v, label=f"reset edge, write LB={v}"))
                elif variant == "no_wr":
                    ops.append(RST(addr=random.choice([LAST_BYTES, random.getrandbits(18)]), data=v,
                                   label=f"reset edge, wdata={v}"))
                elif variant == "wr_data":
                    ops.append(RST(wr=True, addr=DATA, data=v, label=f"reset edge, write DATA={v}"))
                else:
                    ops.append(RST(rd=True, addr=LAST_BYTES, data=v, label=f"reset edge, read LB, wdata={v}"))
            w = random.getrandbits(64)
            gap = idles(random.randint(1, 3)) if variant == "no_wr" and v % 2 else []
            ops += gap + [W(DATA, w, f"DATA after reset with wdata={v} ({variant})")]
            ops += reads(f"reset with wdata={v} ({variant}) then DATA -> 8 bytes", crc_of(low(w, 8)), 8)
            await bus.run(ops)
    # 长复位期间每拍都发读：不出现 reg_rvalid
    await bus.run([RST(rd=True, addr=random.choice([CRC, COUNT])) for _ in range(30)])
    await bus.run(reads("after long reset", 0, 0))
    # 复位紧接复位
    await bus.run([W(DATA, 5), RST(), IDLE(), RST(), RST()] + reads("after back-to-back resets", 0, 0))
    await bus.finish()
    dut._log.info(f"test_reset: {bus.answered} reads, {bus.writes} writes, {bus.edge} edges")


# ---------------------------------------------------------------------------------------------
def chain_frame(data, mid_lb=False):
    """不留空拍的帧：START、DATA...；mid_lb 时帧中途插入一次性 LB（DATA->LB->DATA）。返回 (ops, 吸收的字节)。"""
    ops = [W(START, random.getrandbits(64), "chain START")]
    absorbed = bytearray()
    i = 0
    L = len(data)
    while i < L:
        rem = L - i
        if mid_lb and rem > 8 and random.random() < 0.2:
            n = random.randint(1, 8)
        else:
            n = min(8, rem)
        chunk = data[i:i + n]
        if n < 8:
            ops.append(W(LAST_BYTES, n))
        ops.append(W(DATA, word_from(chunk)))
        absorbed += chunk
        i += n
    return ops, bytes(absorbed)


@cocotb.test()
async def test_b2b(dut):
    """B2B：每拍一个写全部吸收（R-2），帧间零空拍；写后下一拍的读看到写（R-4）；读延迟恰好 2 拍（R-3）。"""
    bus = Bus(dut, strict=True, name="b2b")
    await bus.start()
    stream_writes = 0

    # A：多帧首尾相接、每个沿都是写，链尾零间隔读
    for c in range(40):
        ops = []
        last = b""
        nfr = random.randint(2, 8)
        for _ in range(nfr):
            r = random.random()
            L = random.randint(1, 24) if r < 0.5 else (random.randint(25, 600) if r < 0.9 else 4096)
            fo, last = chain_frame(random.randbytes(L), mid_lb=(c % 2 == 1))
            ops += fo
        stream_writes += len(ops)
        ops += reads(f"chain {c} ({nfr} frames) last frame len {len(last)}", crc_of(last), len(last),
                     order=random.choice(["cc", "nc"]))
        await bus.run(ops)

    # A'：1 字节帧、8 字节帧首尾相接（START,LB=1,DATA,START,LB=1,DATA,... / START,DATA,START,DATA,...）
    for L in (1, 8, 9, 7):
        ops = []
        for _ in range(50):
            fo, last = chain_frame(random.randbytes(L))
            ops += fo
        stream_writes += len(ops)
        await bus.run(ops + reads(f"50 back-to-back {L}-byte frames", crc_of(last), L))

    # A''：3 个 4096 字节帧连续写（每拍一个 DATA）
    ops = []
    for _ in range(3):
        fo, last = chain_frame(random.randbytes(4096))
        ops += fo
    stream_writes += len(ops)
    await bus.run(ops + reads("3 x 4096 back-to-back", crc_of(last), 4096))

    # B：每个写之后下一拍就读（零间隔），START 后、LB 后、DATA 后
    for fi in range(30):
        L = random.randint(1, 200)
        data = random.randbytes(L)
        f = bytearray()
        ops = [W(START, random.getrandbits(64)), R(random.choice([CRC, COUNT]), f"B {fi} zero-gap after START")]
        for i in range(0, L, 8):
            chunk = data[i:i + 8]
            if len(chunk) < 8:
                ops += [W(LAST_BYTES, len(chunk)), R(CRC, f"B {fi} zero-gap after LB", crc_of(f))]
            ops.append(W(DATA, word_from(chunk)))
            f += chunk
            ops += reads(f"B {fi} zero-gap after DATA ({len(f)} bytes)", crc_of(f), len(f),
                         order=random.choice(["cc", "nc"]))
        await bus.run(ops)

    # C：写读交替，每个沿都有访问：DATA, R, DATA, R, ...
    f = bytearray()
    ops = [W(START, 0)]
    for k in range(400):
        w = rand_word()
        f += low(w, 8)
        ops += [W(DATA, w), R(CRC if k % 2 else COUNT, f"C alternate {k}")]
    await bus.run(ops + reads("C end", crc_of(f), len(f)))

    await bus.finish()
    assert all(x == 2 for x in bus.latencies), f"latencies {sorted(set(bus.latencies))}"
    METRICS["b2b_stream_writes"] = stream_writes
    dut._log.info(f"test_b2b: {stream_writes} writes in gapless streams, {bus.answered} reads, {bus.edge} edges")


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_func_frames(dut):
    """FUNC_FRAMES：1000 个随机帧（1..4096 字节，8 种帧尾，含 1、7、8、9、4095、4096），每帧末读 CRC/COUNT。"""
    bus = Bus(dut, name="func_frames")
    await bus.start()
    lengths = [1, 7, 8, 9, 4095, 4096, 2, 3, 4, 5, 6, 15, 16, 17, 4088, 4089, 4090, 4091, 4092, 4093, 4094]
    while len(lengths) < 1000:
        lengths.append(random.randint(1, 4096))
    random.shuffle(lengths)
    tails = [sum(1 for L in lengths if L % 8 == c) for c in range(8)]
    assert min(tails) >= 60, f"[test bug] tail classes {tails}"
    for must in (1, 7, 8, 9, 4095, 4096):
        assert must in lengths
    total_bytes = 0
    for k, L in enumerate(lengths):
        data = random.randbytes(L)
        ops = frame_writes(data, gap_prob=0.08, garbage="ff" if k % 5 == 0 else "random")
        if random.random() < 0.5:
            ops += idles(random.randint(1, 3))
        want = zlib.crc32(data)
        ops += reads(f"frame {k} len {L}", want, L, order=random.choice(["cc", "nc"]),
                     gap=random.choice([0, 0, 1, 3]))
        await bus.run(ops)
        total_bytes += L
    await bus.finish()
    assert bus.answered == 2 * len(lengths), f"answered {bus.answered}, want {2 * len(lengths)}"
    METRICS["frames"] = len(lengths)
    dut._log.info(f"test_func_frames: {len(lengths)} frames, {total_bytes} bytes, tails {tails}, "
                  f"{bus.edge} edges")
