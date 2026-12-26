"""aes128_enc 的合同测试（KAT、RANDOM、KEY_REUSE、START_STATUS、KEY_WO）和 spec 规则测试（R-2/R-3/R-8、R-7）。

只通过顶层端口驱动和观察。期望密文全部由 Python cryptography 库（aes_ref.aes128）计算；FIPS-197 两条向量
另与标准文本常数对照（aes_ref 导入时自检）。逐拍台架和 spec 模型见 aes_bench.py；测试计划见 notes/test-plan.md。
"""
import random
from collections import Counter

import cocotb

from aes_bench import (A_BLOCKS, A_CT0, A_CT1, A_DROPPED, A_ID, A_KEY0, A_KEY1, A_PT0, A_PT1, A_STATUS,
                       ADDR_BITS, ID_VALUE, L_MAX, Bus, Stream, poll_done, rname, setup_model, start_block,
                       write_key)
from aes_ref import C1_REGS, FIPS, M64, M128, aes128, join, split

TOP = "aes128_enc"
CLOCK_PERIOD_NS = 10
METRICS = {}

ONES64 = M64


async def new_bus(dut):
    bus = Bus(dut, CLOCK_PERIOD_NS)
    await bus.start()
    return bus


# ---------------------------------------------------------------- KAT
@cocotb.test()
async def test_kat(dut):
    """FIPS-197 附录 B 和 C.1：大端写入密钥和明文，CT0/CT1 与标准文本密文逐位相同（快节奏和慢节奏各几次）。"""
    bus = await new_bus(dut)
    s = Stream(bus, "KAT")
    std = {name: (k, p, c) for name, k, p, c in FIPS}
    order = ["C.1", "B", "C.1", "B", "B", "C.1"]
    for i, name in enumerate(order):
        k, p, c = std[name]
        # 期望值直接用标准文本常数（aes_ref 已核对 cryptography 与之相同）
        await s.block(p, key_now=k, want=c)
    assert await s.finish() == len(order)
    # 慢节奏（像板上主机）：每次访问之间空几十拍，写密钥顺序反过来（KEY1 先），逐寄存器与合同给的 C.1 常数对照
    k, p, c = std["C.1"]
    k0, k1 = split(k)
    p0, p1 = split(p)
    for a, v in ((A_KEY1, k1), (A_KEY0, k0), (A_PT0, p0), (A_PT1, p1)):
        await bus.write(a, v)
        await bus.idle(37)
    st = await bus.read(A_STATUS)
    ct0 = await bus.read(A_CT0)
    ct1 = await bus.read(A_CT1)
    assert st & 1, f"KAT C.1 慢节奏：写 PT1 后 {4 * 37} 拍读 STATUS = {st:#x}，DONE 不是 1"
    assert ct0 == C1_REGS["CT0"], f"KAT C.1 慢节奏：CT0 = {ct0:#018x}，标准为 {C1_REGS['CT0']:#018x}"
    assert ct1 == C1_REGS["CT1"], f"KAT C.1 慢节奏：CT1 = {ct1:#018x}，标准为 {C1_REGS['CT1']:#018x}"
    k, p, c = std["B"]
    await write_key(bus, k)
    await bus.idle(20)
    await start_block(bus, p)
    await bus.idle(40)
    got = join(await bus.read(A_CT0), await bus.read(A_CT1))
    assert got == c, f"KAT B 慢节奏：CT = {got:032x}，标准为 {c:032x}"
    print(f"KAT：{len(order) + 2} 块与 FIPS-197 附录 B / C.1 文本逐位相同；L 观察值 {sorted(set(s.lat))}")


# ---------------------------------------------------------------- RANDOM
@cocotb.test()
async def test_random(dut):
    """10,000 块，每块一个新的随机密钥和随机明文，按最快节奏，每块密文与 cryptography 逐位比对。"""
    N = 10000
    bus = await new_bus(dut)
    s = Stream(bus, "RANDOM")
    keys = set()
    for i in range(N):
        while True:
            k = random.getrandbits(128)
            if k not in keys:
                break
        keys.add(k)
        await s.block(random.getrandbits(128), key_now=k)
    checked = await s.finish()
    assert len(keys) == N
    assert checked == N, f"RANDOM：只比对了 {checked} 块，应为 {N}"
    METRICS["blocks"] = checked
    print(f"RANDOM：{checked} 块（{len(keys)} 个不同密钥）逐位相同；第一次读到 DONE 的读相对 PT1 写的沿：{dict(Counter(s.lat))}；"
          f"共 {bus.e} 拍")


# ---------------------------------------------------------------- KEY_REUSE
@cocotb.test()
async def test_key_reuse(dut):
    """一个密钥写一次后连续 1,000 块只换明文；换密钥后的第一块即用新密钥；全 0、全 1 密钥各连续几十块。"""
    bus = await new_bus(dut)
    s = Stream(bus, "KEY_REUSE")
    k1 = random.getrandbits(128)
    await s.block(random.getrandbits(128), key_now=k1)
    for _ in range(999):
        await s.block(random.getrandbits(128), key_eff=k1)
    assert await s.finish() == 1000
    # 换密钥：第一块必须用新密钥，且这块在旧密钥下的密文与新密钥下不同（测试分得出新旧密钥）
    k2 = random.getrandbits(128)
    for _ in range(3):
        pt = random.getrandbits(128)
        assert aes128(k1, pt) != aes128(k2, pt)
        await s.block(pt, key_now=k2)
        for _ in range(30):
            await s.block(random.getrandbits(128), key_eff=k2)
        k1, k2 = k2, random.getrandbits(128)
    # 极端密钥，配极端和单比特明文
    pts = [0, M128, 1, 1 << 127, 0x80 << 64] + [random.getrandbits(128) for _ in range(40)]
    for kx in (0, M128, 0x0123456789ABCDEFFEDCBA9876543210):
        await s.block(pts[0], key_now=kx)
        for p in pts[1:]:
            await s.block(p, key_eff=kx)
    # 慢节奏：写一次密钥，块之间空闲上百拍（像主机），密钥仍然有效
    kx = random.getrandbits(128)
    await write_key(bus, kx)
    for _ in range(5):
        await bus.idle(150)
        await s.block(random.getrandbits(128), key_eff=kx)
    n = await s.finish()
    assert n == 1000 + 3 * 31 + 3 * len(pts) + 5
    print(f"KEY_REUSE：{n} 块逐位相同（其中一个密钥连续 1,000 块）")


# ---------------------------------------------------------------- KEY_WO
@cocotb.test()
async def test_key_wo(dut):
    """KEY0/KEY1 读出恒为 0（写前、写后、进行中、完成后、复位后），同时写进去的密钥照样用于加密。"""
    bus = await new_bus(dut)
    keys = [M128, 0xAAAAAAAAAAAAAAAA5555555555555555, FIPS[0][1], FIPS[1][1]] + \
           [random.getrandbits(128) for _ in range(24)]
    for a in (A_KEY0, A_KEY1):
        v = await bus.read(a)
        assert v == 0, f"KEY_WO：复位后读 {rname(a)} = {v:#018x}，应为 0"
    for i, key in enumerate(keys):
        await write_key(bus, key)
        for a in (A_KEY0, A_KEY1):
            v = await bus.read(a)
            assert v == 0, f"KEY_WO 第 {i} 个密钥 {key:032x}：写后读 {rname(a)} = {v:#018x}，应为 0（密钥只写）"
        pt = random.getrandbits(128)
        t = await start_block(bus, pt)
        r = await bus.tick(read=A_KEY0 if i % 2 else A_KEY1, note="KEY_WO 进行中读密钥")
        await bus.drain()
        assert r.data == 0, f"KEY_WO 第 {i} 个密钥：进行中（沿 {r.edge}）读 {rname(r.addr)} = {r.data:#018x}，应为 0"
        await poll_done(bus, t, f"KEY_WO 第 {i} 块")
        await bus.drain()
        got = join(await bus.read(A_CT0), await bus.read(A_CT1))
        want = aes128(key, pt)
        assert got == want, (f"KEY_WO 第 {i} 个密钥 {key:032x}：CT = {got:032x}，cryptography 期望 {want:032x}"
                             f"（读出为 0 的密钥寄存器仍须用于加密）")
        for a in (A_KEY1, A_KEY0):
            v = await bus.read(a)
            assert v == 0, f"KEY_WO 第 {i} 个密钥：完成后读 {rname(a)} = {v:#018x}，应为 0"
    await bus.reset(2)
    for a in (A_KEY0, A_KEY1):
        v = await bus.read(a)
        assert v == 0, f"KEY_WO：复位后读 {rname(a)} = {v:#018x}，应为 0"
    print(f"KEY_WO：{len(keys)} 个密钥，读出全为 0，密文全部正确")


# ---------------------------------------------------------------- START_STATUS
@cocotb.test()
async def test_start_status(dut):
    """R-1、R-4、R-5、R-6（每个读都与 spec 逐沿模型比对）：L 固定且 ≤16；DONE/BUSY 逐沿；完成后 CT 为这一块的
    密文；下一块启动后 DONE 清 0 直到完成；进行中读 CT 为上一块；BUSY 时写 PT1 不启动、DROPPED+1；进行中写
    KEY/PT0 只影响以后的块；只写 PT1 沿用 PT0；只改 KEY0 或 KEY1 的半密钥；读 STATUS 不清 DONE；只读寄存器写忽略。"""
    rng = random.Random(random.getrandbits(64))
    bus = await new_bus(dut)
    L = await setup_model(bus, rng, "START_STATUS 测 L")
    METRICS["latency_cycles"] = L
    m = bus.model
    print(f"START_STATUS：测得 L = {L}（写 PT1 的沿 t 到第一次读到 DONE=1 的读的沿）")

    # 复位后各寄存器（与下面的动作同在一个测试里）
    for a in range(12):
        await bus.tick(read=a, note="复位后")
    await bus.drain()

    async def status_every_edge(t, until, tag):
        """沿 t+1..t+until 每拍读 STATUS（模型逐沿比对）；返回第一次读到 DONE 的偏移。"""
        rs = []
        while bus.e + 1 <= t + until:
            rs.append(await bus.tick(read=A_STATUS, note=tag))
        await bus.drain()
        first = next((r.edge - t for r in rs if r.data & 1), None)
        assert first == L, f"{tag}：第一次 DONE=1 在 t+{first}，应在 t+{L}（L 对每块都相同，R-1）"
        return first

    # 1) 120 块：随机/极端的密钥和明文，每块 STATUS 逐沿读，L 每块相同，完成后 CT 正确
    specials = [(0, 0), (M128, M128), (0, M128), (M128, 0)]
    nblk = 0
    for i in range(120):
        k, p = specials[i] if i < len(specials) else (rng.getrandbits(128), rng.getrandbits(128))
        t = await start_block(bus, p, k)
        await status_every_edge(t, L + 2, f"块 {i}")
        got = join(await bus.read(A_CT0, f"块 {i} CT0"), await bus.read(A_CT1, f"块 {i} CT1"))
        assert got == aes128(k, p), f"块 {i}：CT = {got:032x}，cryptography 期望 {aes128(k, p):032x}"
        nblk += 1
        if i % 2:   # 块之间有时空闲
            await bus.idle(rng.randrange(1, 20))
    assert await bus.read(A_BLOCKS) == nblk

    # 2) 进行中的各种动作，逐个偏移 k = 1..L+1 扫（k ≤ L-1 时 BUSY；k = L-1 是完成沿；k ≥ L 已完成）
    key = rng.getrandbits(128)
    await write_key(bus, key)
    actions = ["write_pt1", "write_key0", "write_key1", "write_pt0", "read_ct0", "read_ct1", "read_pt1"]
    for act in actions:
        for k in range(1, L + 2):
            prev_ct = (m.ct0, m.ct1)
            pt = rng.getrandbits(128)
            t = await start_block(bus, pt)
            while bus.e + 1 < t + k:
                await bus.tick()
            v = rng.getrandbits(64)
            if act == "write_pt1":
                await bus.write(A_PT1, v, f"t+{k} 写 PT1")
            elif act == "write_key0":
                await bus.write(A_KEY0, v)
            elif act == "write_key1":
                await bus.write(A_KEY1, v)
            elif act == "write_pt0":
                await bus.write(A_PT0, v)
            else:
                a = {"read_ct0": A_CT0, "read_ct1": A_CT1, "read_pt1": A_PT1}[act]
                r = await bus.tick(read=a, note=f"块进行中 t+{k} 读 {rname(a)}")
                await bus.drain()
                if act in ("read_ct0", "read_ct1") and k < L:
                    want = prev_ct[0] if a == A_CT0 else prev_ct[1]
                    assert r.data == want, (f"沿 t+{k}（块进行中）读 {rname(a)} = {r.data:#018x}，应为上一块的 "
                                            f"{want:#018x}（R-6）")
            # 等这一块（或 k ≥ L 时被 PT1 写新启动的块）完成；模型逐个读比对 STATUS、CT
            while m.busy:
                await bus.tick(read=A_STATUS, note=f"{act} t+{k} 后轮询")
            await bus.tick(read=A_STATUS, note="等这一块完成")
            for a in (A_CT0, A_CT1, A_DROPPED, A_BLOCKS, A_PT0, A_PT1):
                await bus.tick(read=a, note=f"{act} t+{k} 之后")
            await bus.drain()
            # 下一块只写 PT1：看进行中写进去的 KEY/PT0 是否用于以后的块
            if act in ("write_key0", "write_key1", "write_pt0"):
                t2 = bus.e + 1
                await bus.write(A_PT1, rng.getrandbits(64), "只写 PT1")
                while m.busy:
                    await bus.tick(read=A_STATUS, note="等这一块完成")
                for a in (A_STATUS, A_CT0, A_CT1):
                    await bus.tick(read=a, note=f"{act} t+{k} 的下一块（只写 PT1，沿 {t2}）")
                await bus.drain()
    assert m.dropped == L - 1, f"台架自检：DROPPED 应计 {L - 1} 次"
    v = await bus.read(A_DROPPED)
    assert v == L - 1, f"BUSY 时写 PT1 的 {L - 1} 次（偏移 t+1..t+{L - 1}）应使 DROPPED = {L - 1}，读到 {v}"

    # 3) 只写 PT1 沿用 PT0；只改半个密钥
    await bus.reset(2)
    for step in range(12):
        what = step % 4
        if what == 0:
            await bus.write(A_PT0, rng.getrandbits(64))
        elif what == 1:
            await bus.write(A_KEY0, rng.getrandbits(64))
        elif what == 2:
            await bus.write(A_KEY1, rng.getrandbits(64))
        t = bus.e + 1
        await bus.write(A_PT1, rng.getrandbits(64), "只写 PT1 启动")
        await status_every_edge(t, L + 1, f"半密钥/沿用 PT0 第 {step} 步")
        for a in (A_CT0, A_CT1, A_PT0, A_PT1):
            await bus.tick(read=a, note=f"半密钥/沿用 PT0 第 {step} 步")
        await bus.drain()

    # 4) DONE 保持：完成后空闲很久、反复读 STATUS 都是 0x1；只读寄存器写忽略
    for _ in range(10):
        await bus.idle(rng.randrange(1, 30))
        await bus.tick(read=A_STATUS, note="完成后 DONE 保持")
    for a in (A_ID, A_STATUS, A_CT0, A_CT1, A_BLOCKS, A_DROPPED):
        await bus.write(a, rng.getrandbits(64), f"写只读寄存器 {rname(a)}")
        for b in (A_ID, A_STATUS, A_CT0, A_CT1, A_BLOCKS, A_DROPPED):
            await bus.tick(read=b, note=f"写只读寄存器 {rname(a)} 之后")
    await bus.drain()
    print(f"START_STATUS：L = {L}，共 {m.blocks} 块（本次复位以来），全部读与 spec 模型一致；{bus.answered} 次读")


@cocotb.test()
async def test_start_status__random(dut):
    """随机总线流量（随机地址的读、随机寄存器的写、频繁的 PT1 启动和进行中写、偶尔的同拍读写和复位），
    约 40,000 拍，每个读都与 spec 逐沿模型比对。"""
    rng = random.Random(random.getrandbits(64))
    bus = await new_bus(dut)
    L = await setup_model(bus, rng, "START_STATUS 随机 测 L")
    METRICS["latency_cycles"] = L
    m = bus.model
    regs = list(range(10))
    for _ in range(40000):
        x = rng.random()
        if x < 0.25:
            await bus.tick()
        elif x < 0.60:
            a = rng.choice(regs + regs + [A_STATUS] * 4 + [A_CT0, A_CT1] * 3) if rng.random() < 0.95 \
                else rng.randrange(1 << ADDR_BITS)
            await bus.tick(read=a, note="随机流量")
        elif x < 0.985:
            a = rng.choice([A_KEY0, A_KEY1, A_PT0, A_PT1, A_PT1, A_PT1, A_PT0, A_ID, A_CT0, A_STATUS])
            await bus.tick(write=a, wdata=rng.getrandbits(64), note="随机流量")
        elif x < 0.997:
            a = rng.choice(regs)
            await bus.tick(read=a, write=a, wdata=rng.getrandbits(64), note="随机流量 同拍读写")
        else:
            for _ in range(rng.randrange(1, 4)):
                await bus.tick(rst=True, read=A_ID if rng.random() < 0.5 else None)
    await bus.drain()
    for a in regs:
        await bus.tick(read=a, note="随机流量之后")
    await bus.drain()
    assert m.total > 500, f"台架自检：随机流量只完成了 {m.total} 块"
    print(f"START_STATUS 随机：L = {L}，{bus.answered} 次读、共完成 {m.total} 块，全部与模型一致")


# ---------------------------------------------------------------- spec 规则：R-2 读时序、R-3 快照、R-8 全译码、ID
@cocotb.test()
async def test_bus_rules(dut):
    """R-2：读延迟恰好 1 拍、每拍可连读、rvalid 一拍；R-3：读到该沿写之前的值（含同拍读写）；R-8：18 位全译码，
    未定义地址读 0、写忽略（含 0x20002 这类别名，PT1 的别名不启动）；ID 常数。每个读与 spec 模型比对。"""
    rng = random.Random(random.getrandbits(64))
    bus = await new_bus(dut)
    L = await setup_model(bus, rng, "R-2/R-3/R-8 测 L")
    m = bus.model
    bus.lats.clear()
    # 先放进一些非零状态：密钥、PT、一块完成、一次 DROPPED
    key, pt = rng.getrandbits(128), rng.getrandbits(128)
    t = await start_block(bus, pt, key)
    await bus.write(A_PT1, rng.getrandbits(64))
    while m.busy:
        await bus.tick()
    await bus.idle(2)
    v = await bus.read(A_ID)
    assert v == ID_VALUE, f"ID 读到 {v:#018x}，应为 {ID_VALUE:#018x}"
    # R-2：每拍一次读，连续读整个 18 位地址空间（未定义地址读 0）
    for a in range(1 << ADDR_BITS):
        await bus.tick(read=a, note="全地址连读")
    await bus.drain()
    # R-3：写后下一沿读到新值；同拍读写读到旧值
    for a in (A_PT0, A_KEY0):
        for _ in range(4):
            v = rng.getrandbits(64)
            await bus.write(a, v)
            await bus.tick(read=a, note="写后下一沿")
            await bus.tick(read=a, write=a, wdata=rng.getrandbits(64), note="同拍读写：读写之前的值")
            await bus.tick(read=a, note="同拍读写之后")
    t = bus.e + 1
    await bus.tick(read=A_PT1, write=A_PT1, wdata=rng.getrandbits(64), note="同拍读写 PT1（启动）")
    await bus.tick(read=A_STATUS, note="R-3 例：PT1 写后下一沿读 STATUS = BUSY")
    while m.busy:
        await bus.tick(read=A_STATUS, note="等这一块完成")
    await bus.drain()
    # R-8：写每个已定义寄存器的别名（高位任一位为 1）和 10..15：全部忽略；PT1 的别名不启动
    before = {a: m.value(a) for a in range(10)}
    for r in range(10):
        for b in range(4, ADDR_BITS):
            await bus.write(r | (1 << b), rng.getrandbits(64), "别名写")
    for a in range(10, 16):
        await bus.write(a, rng.getrandbits(64), "未定义地址写")
    for a in list(range(10)) + [A_KEY0 | (1 << 17), A_PT1 | (1 << 4), 0x3FFFF]:
        await bus.tick(read=a, note="别名写之后")
    await bus.drain()
    assert {a: m.value(a) for a in range(10)} == before
    # 别名写没有改密钥：只写 PT1 启动，密文仍是原密钥的
    t = bus.e + 1
    await bus.write(A_PT1, rng.getrandbits(64))
    while m.busy:
        await bus.tick(read=A_STATUS, note="等这一块完成")
    for a in (A_CT0, A_CT1, A_BLOCKS):
        await bus.tick(read=a, note="别名写后的块")
    await bus.drain()
    bad = Counter(x for x in bus.lats if x != 1)
    assert not bad, f"R-2：读延迟应恒为 1 拍（沿 t 读、沿 t+1 采样到 rvalid），实测分布 {dict(Counter(bus.lats))}"
    print(f"R-2/R-3/R-8：{len(bus.lats)} 次读，延迟全为 1 拍；全地址空间 {1 << ADDR_BITS} 个地址连读一致")


# ---------------------------------------------------------------- spec 规则：R-7 复位
@cocotb.test()
async def test_reset_rules(dut):
    """R-7：复位清密钥、PT、CT、DONE/BUSY、BLOCKS、DROPPED，丢弃进行中的块（之后不再完成）；复位后不写密钥即用全 0
    密钥；复位沿吞掉在途的读、复位中发起的读不应答、复位前两沿的读照常应答；复位中的写被忽略；1 拍复位也完整。"""
    rng = random.Random(random.getrandbits(64))
    bus = await new_bus(dut)
    L = await setup_model(bus, rng, "R-7 测 L")
    m = bus.model

    async def dirty():
        """放进非零状态：密钥、PT、完成一块、一次 DROPPED。"""
        k, p = rng.getrandbits(128), rng.getrandbits(128)
        t = await start_block(bus, p, k)
        await bus.write(A_PT1, rng.getrandbits(64))
        while m.busy:
            await bus.tick()
        assert m.blocks and m.dropped and m.ct0

    async def check_all(tag):
        for a in range(12):
            await bus.tick(read=a, note=tag)
        await bus.drain()

    # 1) 进行中的块在每个偏移被复位丢弃；复位后不再完成；复位后全 0 密钥
    for k in range(1, L + 1):
        await dirty()
        t = await start_block(bus, rng.getrandbits(128), rng.getrandbits(128))
        while bus.e + 1 < t + k:
            await bus.tick()
        await bus.reset(1 + k % 3)
        for _ in range(L + 4):
            await bus.tick(read=A_STATUS, note=f"块在 t+{k} 被复位之后")
        await check_all(f"t+{k} 复位之后")
        # 复位清密钥：只写 PT0、PT1，用全 0 密钥
        pt = rng.getrandbits(128)
        await start_block(bus, pt)
        while m.busy:
            await bus.tick(read=A_STATUS, note="等这一块完成")
        await check_all(f"t+{k} 复位后全 0 密钥的块")
        assert join(m.ct0, m.ct1) == aes128(0, pt)

    # 2) 读与复位：沿 e-1 的读被吞，沿 e-2 的读照常应答，复位中发起的读不应答（之后的杂散 rvalid 会被台架抓住）
    await dirty()
    for gap in (0, 1, 2):
        await bus.tick(read=A_ID, note=f"复位前 {gap + 1} 沿的读")
        await bus.idle(gap)
        await bus.reset(1, read=A_ID)
        await bus.tick(read=A_STATUS, note="复位后第一拍")
        await bus.idle(3)
        await bus.drain()
    # 3) 复位中的写被忽略（包括 PT1：不启动；KEY：不留下）
    await dirty()
    for a in (A_KEY0, A_KEY1, A_PT0, A_PT1, A_PT1):
        await bus.tick(rst=True, write=a, wdata=rng.getrandbits(64) | 1)
    await check_all("复位中写之后")
    for _ in range(L + 2):
        await bus.tick(read=A_STATUS, note="复位中写 PT1 不启动")
    pt = rng.getrandbits(128)
    await start_block(bus, pt)
    while m.busy:
        await bus.tick()
    await check_all("复位中写密钥被忽略：仍是全 0 密钥")
    assert join(m.ct0, m.ct1) == aes128(0, pt)
    print(f"R-7：L = {L}，各项复位行为与 spec 模型一致，{bus.answered} 次读")
