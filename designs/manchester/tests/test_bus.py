"""BUS：顶层 manchester 的寄存器总线和寄存器表（spec §2、§7.3–§7.5）。

- 每个读恰好一个 reg_rvalid 高拍（≤1023 拍，且按 §2 为固定的 Lrd ∈ 1..4），没有读时不发（全程监视）。
- 复位值（表中每个可读寄存器）、只写寄存器读 0、未列序号读 0 且写被忽略（含高位别名，18 位全译码）。
- 读写行为：CTRL bit0、DIV 32 位、FLIPk 17 位；只读寄存器写入无效；RX_DATA/RX_LEN 被写不弹出。
- 写后紧跟读（posted，读在沿 w+1 被采到）看到这次写的效果：DIV、CTRL、FLIP、TX_LEVEL、STATUS、计数器、LAST_REJ。
- TX_START 的四种拒绝（BUSY、LEN、LEVEL、DIV）及组合：LAST_REJ、CNT_START_REJ、STATUS.START_REJ，被拒不发送。
- 回环关闭时发送照常、接收不到；运行中复位使全部寄存器、FIFO、计数器回到复位值，复位期间的写不执行。
- 读返回沿 r 之前的状态：读之后沿 r+1..r+4 的写（DIV、CTRL、FLIPk、TX_DATA）不改变这次读的值，再读得到新值（§2）。
- 复位期间不应答读：沿 r 的读之后立刻复位，复位中再发一个读，从 r 到复位结束后 40 拍没有 reg_rvalid（§1）。
"""
import random

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge

import mc_model as m
from mc_tb import R, check_counters, drain_rx, rand_data, send_frame, top_setup, wait_idle

TOP = "manchester"

READABLE = ["ID", "VERSION", "CTRL", "DIV"] + [f"FLIP{k}" for k in range(8)] + [
    "STATUS", "TX_LEVEL", "RX_LEVEL", "LAST_REJ", "TX_DIV_ACTIVE"] + m.COUNTERS
UNLISTED = ([i for i in range(0x02, 0x20)] + [0x25, 0x26, 0x27, 0x37, 0x38, 0x3A, 0x3F] +
            [i for i in range(0x4A, 0x50)] + [0x50, 0x60, 0x80, 0xFF, 0x100, 0x120, 0x130, 0x220, 0x1000, 0x1020,
                                             0x4030, 0x8020, 0x10000, 0x10020, 0x10021, 0x10030, 0x10040, 0x1FEFF])
ALIASES = [0x10020, 0x10021, 0x10028, 0x08020, 0x00820, 0x04021, 0x00128]   # 低位与可写寄存器相同


async def check_all(bus, model, what):
    for n in READABLE:
        await bus.read_expect(R[n], model.read(R[n]), what=what)


async def read_with_writes(tb, bus, addr, writes):
    """§2：在沿 r 采到读 addr，在沿 r+off 采到写 (off, waddr, wval)（off ≥ 1，读的 rvalid 出来之前或同时）。
    返回读到的值，它必须是沿 r 之前的状态。读计入 bus.issues / bus.lats（恰好一个 rvalid、固定延迟照样核对）。"""
    d = bus.dut
    wmap = {off: (a, v) for off, a, v in writes}
    last = max(wmap)
    d.reg_addr.value = addr
    d.reg_read.value = 1
    await RisingEdge(d.clk)
    r = tb.edge()
    bus.issues.append(r)
    k = 0
    got = None
    while True:
        # 现在在沿 r+k 的回调里：驱动沿 r+k+1 采到的输入
        d.reg_read.value = 0
        if k + 1 in wmap:
            a, v = wmap[k + 1]
            d.reg_addr.value = a
            d.reg_wdata.value = v & m.MASK64
            d.reg_write.value = 1
            bus.nwrites += 1
        else:
            d.reg_write.value = 0
        await ReadOnly()
        if got is None and d.reg_rvalid.value.is_resolvable and int(d.reg_rvalid.value) == 1:
            got = int(d.reg_rdata.value)
            bus.lats.append(k + 1)
        await RisingEdge(d.clk)
        k += 1
        if got is not None and k >= last:
            break
        if k > 1100:
            raise AssertionError(f"读 0x{addr:05x} 在沿 {r} 发出（其后 {sorted(wmap)} 拍有写），1100 拍内没有 reg_rvalid")
    d.reg_write.value = 0
    return got, r


@cocotb.test()
async def test_bus(dut):
    rng = random.Random(random.getrandbits(64))
    tb, bus = await top_setup(dut)
    model = m.Top()

    # ---- 复位值（表中每个寄存器）、只写寄存器读 0
    for n in READABLE:
        await bus.read_expect(R[n], m.RESET_VALUES[n], what="复位后 ")
    for n in ("TX_DATA", "TX_START", "CLEAR"):
        await bus.read_expect(R[n], 0, what="复位后（只写寄存器读 0）")
    # ---- 未列序号读 0
    for a in UNLISTED:
        await bus.read_expect(a, 0, what=f"未列序号 0x{a:05x} ")
    # ---- 读写行为与位宽
    await bus.write(R["CTRL"], m.MASK64)
    model.write(R["CTRL"], m.MASK64)
    await bus.read_expect(R["CTRL"], 1, what="写 CTRL=全 1 后紧跟 ")
    await bus.read_expect(R["STATUS"], model.status(), what="LOOPBACK=1 后 ")
    await bus.write(R["CTRL"], 0xFFFFFFFE)
    model.write(R["CTRL"], 0xFFFFFFFE)
    await bus.read_expect(R["CTRL"], 0, what="写 CTRL=0xFFFFFFFE 后紧跟 ")
    for v in (0xFFFFFFFF_12345678, 0xFFFFFFFF, 0, 0x8000_0001, 100):
        await bus.write(R["DIV"], v)
        model.write(R["DIV"], v)
        await bus.read_expect(R["DIV"], v & m.MASK32, what=f"写 DIV=0x{v:x} 后紧跟 ")
    vals = [rng.randrange(1 << 64) for _ in range(8)]
    for k in range(8):
        await bus.write(R[f"FLIP{k}"], vals[k])
        model.write(R[f"FLIP{k}"], vals[k])
        await bus.read_expect(R[f"FLIP{k}"], vals[k] & 0x1FFFF, what=f"写 FLIP{k}=0x{vals[k]:x} 后紧跟 ")
    for k in range(8):
        await bus.read_expect(R[f"FLIP{k}"], vals[k] & 0x1FFFF, what=f"八个 FLIP 都写完后 FLIP{k} ")
    # 未列序号和高位别名的写被忽略
    for a in ALIASES + UNLISTED[:8]:
        await bus.write(a, m.MASK64)
    await check_all(bus, model, "向未列序号/别名写全 1 之后 ")
    for a in ALIASES:
        await bus.read_expect(a, 0, what=f"别名 0x{a:05x} ")
    # 只读寄存器的写无效
    for n in READABLE:
        if n in ("CTRL", "DIV") or n.startswith("FLIP"):
            continue
        await bus.write(R[n], m.MASK64)
    await check_all(bus, model, "向只读寄存器写全 1 之后 ")

    # ---- §2：读返回沿 r 之前的状态；读之后、rvalid 之前（沿 r+1..r+4）的写不影响它，再读得到新值
    async def rw_case(rname, writes, what):
        old = model.read(R[rname])
        got, r = await read_with_writes(tb, bus, R[rname], [(o, R[w], v) for o, w, v in writes])
        for _, w, v in sorted(writes):
            model.write(R[w], v)
        new = model.read(R[rname])
        assert old != new, f"测试内部错误：{what} 新旧值相同 0x{old:x}"
        assert got == old, (f"{what}：沿 {r} 读 {rname}，其后 " +
                            "、".join(f"沿 r+{o} 写 {w}=0x{v:x}" for o, w, v in writes) +
                            f"；读得 0x{got:x}，期望写之前的 0x{old:x}（spec §2：返回沿 r 之前的状态）")
        await bus.read_expect(R[rname], new, what=f"{what}之后再读 ")

    cur_div = model.read(R["DIV"])
    await rw_case("DIV", [(1, "DIV", cur_div ^ 0x5A5A)], "读 DIV、沿 r+1 写 DIV")
    await rw_case("DIV", [(2, "DIV", 0x1234_0010)], "读 DIV、沿 r+2 写 DIV")
    await rw_case("DIV", [(1, "DIV", 0x0000_FFFF), (2, "DIV", 0xCAFE_0011)], "读 DIV、沿 r+1 和 r+2 各写一次 DIV")
    await rw_case("CTRL", [(1, "CTRL", 1)], "读 CTRL、沿 r+1 写 CTRL=1")
    await rw_case("CTRL", [(2, "CTRL", 0)], "读 CTRL、沿 r+2 写 CTRL=0")
    await rw_case("STATUS", [(1, "CTRL", 1)], "读 STATUS、沿 r+1 写 CTRL=1（LOOPBACK 位）")
    await rw_case("STATUS", [(2, "CTRL", 0)], "读 STATUS、沿 r+2 写 CTRL=0（LOOPBACK 位）")
    for k in range(8):
        off = k % 4 + 1
        v = rng.randrange(1 << 17) | (1 << 16 if k & 1 else 0)
        if v == model.read(R[f"FLIP{k}"]):
            v ^= 1
        await rw_case(f"FLIP{k}", [(off, f"FLIP{k}", v)], f"读 FLIP{k}、沿 r+{off} 写 FLIP{k}")
    await rw_case("FLIP5", [(1, "FLIP5", 0x1_0123), (2, "FLIP5", 0x0_ABCD), (3, "FLIP6", 0x1_7777)],
                  "读 FLIP5、沿 r+1、r+2 写 FLIP5、r+3 写 FLIP6")
    await rw_case("TX_LEVEL", [(1, "TX_DATA", 0xA5)], "读 TX_LEVEL、沿 r+1 写 TX_DATA")
    await rw_case("TX_LEVEL", [(2, "TX_DATA", 0x5A), (3, "TX_DATA", 0x3C)], "读 TX_LEVEL、沿 r+2、r+3 写 TX_DATA")
    # 恢复后面各段假定的状态：TX FIFO 空、CTRL=0、DIV=100
    for a, v in ((R["CLEAR"], 2), (R["CTRL"], 0), (R["DIV"], 100)):   # CLEAR bit1：清 TX FIFO
        await bus.write(a, v)
        model.write(a, v)
    await check_all(bus, model, "读后紧跟写的检查之后 ")
    bus.check("BUS（读后紧跟写）：")

    # ---- 拒绝：LEVEL、LEN、DIV、组合；写后紧跟读看到 LAST_REJ 和计数器
    for k in range(8):
        await bus.write(R[f"FLIP{k}"], 0)
        model.write(R[f"FLIP{k}"], 0)

    async def start(N, what):
        await bus.write(R["TX_START"], N)
        rej = model.write(R["TX_START"], N)
        await bus.read_expect(R["LAST_REJ"], model.last_rej, what=f"{what}（N=0x{N:x}）写 TX_START 后紧跟 ")
        await bus.read_expect(R["CNT_START_REJ"], model.cnt["CNT_START_REJ"], what=f"{what}（N=0x{N:x}）")
        st = await bus.read(R["STATUS"])
        want = model.status()
        mask = m.ST_TX_BUSY | m.ST_IDLE | m.STICKY | m.ST_LOOPBACK
        assert st & mask == want & mask, f"{what}（N=0x{N:x}）后 STATUS=0x{st:x}，期望 0x{want:x}（比较位 0x{mask:x}）"
        return rej

    assert await start(1, "TX FIFO 空时 TX_START=1 应被拒（LEVEL）") == m.REJ_LEVEL
    assert await start(0, "TX_START=0 应被拒（LEN）") == m.REJ_LEN
    await bus.write(R["CLEAR"], 1)
    model.write(R["CLEAR"], 1)
    await bus.read_expect(R["STATUS"], model.status(), what="CLEAR bit0 后紧跟 ")
    for b in rand_data(rng, 5):
        await bus.write(R["TX_DATA"], b)
        model.write(R["TX_DATA"], b)
        await bus.read_expect(R["TX_LEVEL"], len(model.tx), what="写 TX_DATA 后紧跟 ")
        await bus.read_expect(R["STATUS"], model.status(), what="写 TX_DATA 后 ")
    for N in (1025, m.MASK64, (1 << 32) + 1, 6):
        await start(N, "TX FIFO 有 5 字节时")
    for dv in (15, 65536, 0x10010, 0, 0xFFFFFFFF, 1):
        await bus.write(R["DIV"], dv)
        model.write(R["DIV"], dv)
        assert await start(5, f"DIV=0x{dv:x} 时 TX_START=5 应被拒（DIV）") == m.REJ_DIV
        assert await start(1025, f"DIV=0x{dv:x} 时") == m.REJ_DIV | m.REJ_LEN | m.REJ_LEVEL
    await bus.read_expect(R["TX_DIV_ACTIVE"], 100, what="被拒的开始不改 TX_DIV_ACTIVE：")
    await check_counters(bus, model, "一串被拒的开始之后 ")
    await bus.read_expect(R["TX_LEVEL"], 5, what="被拒的开始不取字节：")

    # ---- 接受一帧；忙时再开始 -> BUSY；帧完成后计数
    await bus.write(R["DIV"], 16)
    model.write(R["DIV"], 16)
    await bus.write(R["CTRL"], 1)
    model.write(R["CTRL"], 1)
    for b in rand_data(rng, 5):
        await bus.write(R["TX_DATA"], b)
        model.write(R["TX_DATA"], b)
    await bus.write(R["TX_START"], 4)
    assert model.write(R["TX_START"], 4) == 0
    st = await bus.read(R["STATUS"])
    assert st & m.ST_TX_BUSY and not st & m.ST_IDLE, f"写 TX_START=4 后紧跟读 STATUS=0x{st:x}，期望 TX_BUSY=1、IDLE=0"
    await bus.read_expect(R["TX_DIV_ACTIVE"], 16, what="接受 D=16 的帧后 ")
    await bus.read_expect(R["LAST_REJ"], model.last_rej, what="接受的开始不改 LAST_REJ：")
    assert await start(1, "忙时 TX_START=1 应被拒（BUSY）") == m.REJ_BUSY
    await bus.write(R["DIV"], 15)
    model.write(R["DIV"], 15)
    assert await start(2000, "忙时、DIV=15、N=2000") == 0xF
    await bus.write(R["DIV"], 16)
    model.write(R["DIV"], 16)
    await wait_idle(tb, bus, 16, 4, "BUS 的第一帧：")
    model.run_frame()
    await check_all(bus, model, "第一帧完成后 ")
    await drain_rx(bus, model, "第一帧：")
    # ---- RX_DATA / RX_LEN 被写不弹出
    await send_frame(tb, bus, model, 17, [0x3C], push=False, what="第二帧：")
    await bus.write(R["RX_DATA"], m.MASK64)
    await bus.write(R["RX_LEN"], m.MASK64)
    await bus.read_expect(R["RX_LEVEL"], model.read(R["RX_LEVEL"]), what="写 RX_DATA/RX_LEN 之后（不应弹出）")
    await drain_rx(bus, model, "第二帧：")
    # ---- 回环关闭：发送照常，接收不到
    await bus.write(R["CTRL"], 0)
    model.write(R["CTRL"], 0)
    d = rand_data(rng, 3)
    for b in d:
        await bus.write(R["TX_DATA"], b)
        model.write(R["TX_DATA"], b)
    await bus.write(R["TX_START"], 3)
    assert model.write(R["TX_START"], 3) == 0
    await wait_idle(tb, bus, 16, 3, "回环关闭的帧：")
    info = model.run_frame()
    assert not info["rx"]
    await check_all(bus, model, "回环关闭发一帧之后 ")

    # ---- 运行中复位：留下非零状态，复位期间写 DIV
    await bus.write(R["CTRL"], 1)
    model.write(R["CTRL"], 1)
    await send_frame(tb, bus, model, 20, rand_data(rng, 9), what="复位前的帧：")
    for b in rand_data(rng, 7):
        await bus.write(R["TX_DATA"], b)
        model.write(R["TX_DATA"], b)
    await bus.read(R["RX_LEN"])
    model.read(R["RX_LEN"])
    await check_all(bus, model, "复位前 ")
    bus.check("BUS（复位前）：")
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.reg_write.value = 1
    dut.reg_addr.value = R["DIV"]
    dut.reg_wdata.value = 0x55
    await RisingEdge(dut.clk)
    dut.reg_addr.value = R["CTRL"]
    dut.reg_wdata.value = 1
    await RisingEdge(dut.clk)
    dut.reg_write.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    model.reset()
    for n in READABLE:
        await bus.read_expect(R[n], m.RESET_VALUES[n], what="运行中复位之后（复位期间写的 DIV、CTRL 不应生效）")
    await send_frame(tb, bus, model, 16, rand_data(rng, 3), what="复位后的帧：")
    await drain_rx(bus, model, "复位后的帧：")

    # ---- §1/§2：复位期间不应答读。沿 r 采到读，沿 r+1 起 rst_n=0 共 6 拍（其间沿 r+2 再采到一个读），
    #      从沿 r 到复位结束后 40 拍都不得有 reg_rvalid；复位后的读照常恰好一个 rvalid。
    await bus.write(R["DIV"], 0x777)          # 留下非复位值，复位后应回到复位值
    model.write(R["DIV"], 0x777)
    await check_all(bus, model, "读中复位之前 ")
    bus.check("BUS（读中复位之前）：")
    nhi = len(bus.highs)
    dut.reg_addr.value = R["DIV"]
    dut.reg_read.value = 1
    await RisingEdge(dut.clk)
    r = tb.edge()                             # 读在沿 r 被采到（复位前）
    dut.reg_read.value = 0
    dut.rst_n.value = 0                       # 沿 r+1 .. r+6 采到 rst_n=0
    for i in range(1, 7):
        dut.reg_read.value = 1 if i == 2 else 0   # 沿 r+2 采到一个复位中的读
        dut.reg_addr.value = R["ID"]
        await RisingEdge(dut.clk)
    dut.reg_read.value = 0
    dut.rst_n.value = 1                       # 沿 r+7 起采到 rst_n=1
    await RisingEdge(dut.clk)
    end = tb.edge()
    await tb.skip(40)
    stray = [h for h in bus.highs[nhi:] if r <= h <= end + 40]
    assert not stray, (f"沿 {r} 发出读 DIV，沿 r+1..r+6（{r + 1}..{r + 6}）rst_n=0、沿 {r + 2} 又有一个复位中的读："
                       f"在沿 {stray[:5]} 出现了 reg_rvalid（spec §1：复位期间不应答读，复位清掉未完成的读），"
                       f"检查窗口到沿 {end + 40}")
    model.reset()
    bus.highs = bus.highs[:nhi]               # 窗口内已核对为空
    for n in READABLE:
        await bus.read_expect(R[n], m.RESET_VALUES[n], what="读中复位之后（DIV=0x777 应回到复位值）")
    await send_frame(tb, bus, model, 18, rand_data(rng, 4), what="读中复位之后的帧：")
    await drain_rx(bus, model, "读中复位之后的帧：")
    await check_all(bus, model, "BUS 结束 ")

    # ---- rvalid：恰好一个、无读不发、固定延迟
    bus.check("BUS：")
    lats = set(bus.lats)
    assert len(lats) == 1, f"读延迟不固定：见到 {sorted(lats)} 拍（§2 要求所有寄存器同一个 Lrd）"
    lat = lats.pop()
    assert 1 <= lat <= 4, f"读延迟 {lat} 拍，§2 要求 1 ≤ Lrd ≤ 4"
    dut._log.info(f"BUS：{len(bus.issues)} 个读、{bus.nwrites} 个写，读延迟 {lat} 拍")
