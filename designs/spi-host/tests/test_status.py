"""STATUS：状态寄存器正确反映忙、TX 空/满、RX 空（及 rx_full、core_busy、path、LEVELS、ERR），
连续写入多帧时按写入顺序发送并按顺序读回（合同 STATUS；spec R-1..R-9）。

每个访问都与 spi_ref.HostModel（逐拍精确）比对：读出的值是采样沿之前的状态（R-1），应答沿也比对
（普通读延迟 1 拍；WAIT 在 k = 0..960 中第一个“沿前不忙”的沿应答，一直忙则恰好 960，R-7）。
总线用精确模式（每拍采样 rvalid），访问可以背靠背。

各段：复位值；单帧逐拍读 STATUS/LEVELS（busy、tx_empty、core_busy 的每一拍）；WAIT 挂满 960 拍与提前应答；
16 帧成串、顺序读回；RX 满时阻塞、TX 满时写被丢并置 ERR.tx_overflow、被丢的字不出现；RX 空读 valid=0 并置
ERR.rx_underflow；忙时写 CONFIG 被忽略（cfg_busy，忙且非法也是 cfg_busy）、非法 CONFIG 被拒（cfg_bad）；
ERR 写 1 清；未用索引读 0、只读寄存器写忽略；最后是 15,000 个随机访问（短帧，FIFO 反复满/空）。
"""

import random

import cocotb

import spi_ref as R
from spi_bus import Bus

METRICS = {}
N_RANDOM_OPS = 15000

NAMES = {R.ID: "ID", R.CONFIG: "CONFIG", R.TX_DATA: "TX_DATA", R.RX_DATA: "RX_DATA", R.STATUS: "STATUS",
         R.ERR: "ERR", R.COUNTS: "COUNTS", R.MEAS0: "MEAS0", R.MEAS1: "MEAS1", R.LEVELS: "LEVELS"}


def name_of(a):
    if a in NAMES:
        return NAMES[a]
    if R.RX_ALIAS_LO <= a <= R.RX_ALIAS_HI:
        return f"RX_DATA 别名 {a:#x}"
    if R.WAIT_LO <= a <= R.WAIT_HI:
        return f"WAIT {a:#x}"
    return f"未用索引 {a:#x}"


def fmt_status(v):
    bits = ["busy", "tx_empty", "tx_full", "rx_empty", "rx_full", "core_busy", "path"]
    on = [b for i, b in enumerate(bits) if (v >> i) & 1]
    return f"{v:#x}[{' '.join(on) or '-'}]"


def fmt_val(a, v):
    if a == R.STATUS or R.WAIT_LO <= a <= R.WAIT_HI:
        return fmt_status(v)
    if a == R.LEVELS:
        return f"{v:#x}[TX {v & 0x1F} 项, RX {(v >> 8) & 0x1F} 项]"
    if a == R.ERR:
        return f"{v:#x}[{' '.join(n for i, n in enumerate(('cfg_busy', 'cfg_bad', 'tx_overflow', 'rx_underflow')) if (v >> i) & 1) or '-'}]"
    return f"{v:#x}"


class T:
    def __init__(self, dut, bus, model, rng):
        self.dut, self.bus, self.m, self.rng = dut, bus, model, rng
        self.section = ""
        self.cov = {}
        self.ops = 0

    def note(self, k, n=1):
        self.cov[k] = self.cov.get(k, 0) + n

    async def rd(self, a, gap=0):
        s, e, v = await self.bus.read(a, gap=gap, what=name_of(a))
        if R.WAIT_LO <= a <= R.WAIT_HI:
            k, want = self.m.wait_read(s)
            self.note("wait_k960" if k == R.WAIT_MAX else "wait_k0" if k == 0 else "wait_early")
        else:
            k, want = 0, self.m.read(s, a)
        self.ops += 1
        assert e == s + k, (f"[{self.section}] 读 {name_of(a)}（沿 {s} 采样）：在沿 {e} 应答（延迟 {e - s + 1} 拍），"
                            f"应在沿 {s + k} 应答（延迟 {k + 1} 拍；R-1/R-7）；模型状态 {fmt_status(self.m.status())}")
        assert v == want, (f"[{self.section}] 读 {name_of(a)}（沿 {s} 采样、沿 {e} 应答）：读到 {fmt_val(a, v)}，"
                           f"应为 {fmt_val(a, want)}（沿前状态：TX {len(self.m.tx)} 项、RX {len(self.m.rx)} 项、"
                           f"u_spi {'忙' if self.m.core else '闲'}，已完成 {self.m.frames_done} 帧）")
        if a == R.STATUS or R.WAIT_LO <= a <= R.WAIT_HI:
            for i, b in enumerate(("busy", "tx_empty", "tx_full", "rx_empty", "rx_full", "core_busy", "path")):
                self.note(f"{b}={(v >> i) & 1}")
        return v

    async def wr(self, a, d, gap=0):
        s = await self.bus.write(a, d, gap=gap)
        self.m.write(s, a, d)
        self.ops += 1
        return s

    async def tx(self, w, gap=0):
        # R-5：满不满按写沿之前的状态判；同一沿 u_spi 弹出的那一项不算，这次写照样被丢（模型 write() 就是这样）
        s_pred = self.bus._edge_now() + gap
        self.m.advance_through(s_pred - 1)
        full = len(self.m.tx) == R.FIFO_DEPTH
        if full and self.m._next_internal() == s_pred:
            self.note("tx_full_pop_same_edge")
        await self.wr(R.TX_DATA, w | (self.rng.getrandbits(32) << 32), gap)
        if full:
            self.note("tx_dropped")
        return not full

    async def wait_idle(self, limit=40):
        for _ in range(limit):
            v = await self.rd(self.rng.randint(R.WAIT_LO, R.WAIT_HI))
            if not v & 1:
                return
        raise AssertionError(f"[{self.section}] {limit} 次 WAIT 之后仍忙")

    async def drain_rx(self):
        # 每次 WAIT 之后把 RX 弹空：RX 满时 u_spi 不起始（R-6），只等不弹会一直忙
        for _ in range(200):
            while len(self.m.rx):
                await self.rd(R.RX_DATA if self.rng.random() < 0.5 else self.rng.randint(R.RX_ALIAS_LO, R.RX_ALIAS_HI))
            if not (self.m.core or self.m.tx):
                return
            await self.rd(self.rng.randint(R.WAIT_LO, R.WAIT_HI))
        raise AssertionError(f"[{self.section}] 排空 RX 200 轮（每轮一次 WAIT）仍未空闲")


def short_cfg(rng, path=None):
    return R.Cfg(cpol=rng.getrandbits(1), cpha=rng.getrandbits(1), n=rng.choice((8, 16, 32)),
                 lsb=rng.getrandbits(1), path=rng.getrandbits(1) if path is None else path,
                 cs=rng.randint(0, 3), div=rng.choice((0, 0, 0, 1, 2, 3)),
                 setup=rng.randint(1, 4), hold=rng.randint(1, 4))


@cocotb.test()
async def test_status(dut):
    rng = random.Random(0x57A705)
    bus = Bus(dut, exact=True)
    await bus.start()
    r = await bus.reset()
    t = T(dut, bus, R.HostModel(r), rng)

    # ---- 1. 复位值
    t.section = "复位值"
    for a in (R.ID, R.CONFIG, R.STATUS, R.ERR, R.COUNTS, R.MEAS0, R.MEAS1, R.LEVELS, R.TX_DATA, 0x0A):
        await t.rd(a)
    await t.rd(R.RX_DATA)            # RX 空：valid=0，置 rx_underflow
    await t.rd(R.ERR)
    await t.wr(R.ERR, R.ERR_RX_UNF)
    await t.rd(R.ERR)

    # ---- 2. 单帧逐拍：写 TX 后每拍读 STATUS（交替 LEVELS），覆盖整帧和帧后
    t.section = "单帧逐拍"
    for c in (R.Cfg(div=0, setup=1, hold=1, n=8), R.Cfg(cpol=1, cpha=1, n=16, lsb=1, cs=2, div=3, setup=2, hold=5),
              R.Cfg(cpha=1, n=32, cs=3, div=1, setup=7, hold=1, path=1)):
        await t.wr(R.CONFIG, c.word())
        await t.tx(rng.getrandbits(32))
        for i in range(R.busy_after_write(c) + 4):
            await t.rd(R.STATUS if i % 3 else R.LEVELS)
        await t.rd(R.RX_DATA)
        await t.rd(R.MEAS0)
        await t.rd(R.MEAS1)
        await t.rd(R.COUNTS)

    # ---- 3. WAIT：长帧挂满 960 拍、中途变闲提前应答、空闲立即应答
    t.section = "WAIT"
    c = R.Cfg(cpol=1, n=32, cs=1, div=255, setup=255, hold=255)
    await t.wr(R.CONFIG, c.word())
    await t.tx(rng.getrandbits(32))
    await t.wait_idle(limit=25)
    await t.rd(R.WAIT_LO)
    await t.rd(R.WAIT_HI)
    await t.rd(R.RX_DATA)

    # ---- 4. 16 帧成串，顺序读回；中间穿插 STATUS/LEVELS
    t.section = "成串与顺序"
    for path in (0, 1, 0):
        c = short_cfg(rng, path)
        await t.wr(R.CONFIG, c.word())
        for i in range(16):
            await t.tx(rng.getrandbits(32), gap=rng.choice((0, 0, 1)))
            if i % 4 == 3:
                await t.rd(R.LEVELS)
        await t.rd(R.STATUS)
        await t.drain_rx()
        await t.rd(R.COUNTS)

    # ---- 5. RX 满阻塞、TX 满、溢出丢弃
    t.section = "RX 满/TX 满/溢出"
    c = R.Cfg(div=0, setup=1, hold=1, n=8)
    await t.wr(R.CONFIG, c.word())
    for _ in range(16):
        await t.tx(rng.getrandbits(32))
    await t.wait_idle()
    await t.rd(R.STATUS)          # rx_full=1，不忙
    await t.rd(R.LEVELS)
    for _ in range(16):
        await t.tx(rng.getrandbits(32))   # RX 满：不起始，TX 填满
    await t.rd(R.STATUS)          # busy、tx_full、rx_full
    await t.rd(R.LEVELS)
    for _ in range(3):
        await t.tx(rng.getrandbits(32))   # 被丢，tx_overflow
    await t.rd(R.ERR)
    await t.rd(rng.randint(R.WAIT_LO, R.WAIT_HI))   # 一直忙（RX 满阻塞）：挂满 960
    for _ in range(4):
        await t.rd(R.RX_DATA)     # 每读一个放行一帧
        for _ in range(rng.randint(0, 25)):
            await t.rd(R.STATUS)
    await t.drain_rx()
    await t.rd(R.LEVELS)
    await t.wr(R.ERR, R.ERR_TX_OVF)
    await t.rd(R.ERR)

    # ---- 6. CONFIG：忙时被忽略、非法被拒
    t.section = "CONFIG 忙/非法"
    c = R.Cfg(n=16, div=40, setup=3, hold=3, path=0)
    await t.wr(R.CONFIG, c.word())
    await t.tx(rng.getrandbits(32))
    await t.wr(R.CONFIG, short_cfg(rng, 1).word())          # 忙：忽略
    await t.rd(R.CONFIG)
    await t.rd(R.ERR)
    await t.wr(R.CONFIG, short_cfg(rng, 1).word() | 0xC)    # 忙且非法：cfg_busy
    await t.rd(R.STATUS)
    await t.drain_rx()
    await t.rd(R.MEAS0)                                      # 仍是原配置的帧
    await t.wr(R.ERR, R.ERR_CFG_BUSY)
    await t.rd(R.ERR)
    for bad in (lambda w: w | 0xC, lambda w: w & ~(0xFF << 16), lambda w: w & ~(0xFF << 24)):
        await t.wr(R.CONFIG, bad(short_cfg(rng, 1).word()))  # 不忙但非法：拒，path 不变
        await t.rd(R.CONFIG)
        await t.rd(R.ERR)
        await t.rd(R.STATUS)
        await t.wr(R.ERR, R.ERR_CFG_BAD)
    await t.wr(R.CONFIG, short_cfg(rng, 1).word() | (0xDEADBEEF << 32))   # 合法：[63:32] 读 0
    await t.rd(R.CONFIG)
    await t.rd(R.STATUS)

    # ---- 7. ERR 写 1 清：四位都置起，再按随机掩码逐步清
    t.section = "ERR 写 1 清"
    for _ in range(6):
        await t.rd(R.RX_DATA)                                # rx_underflow
        await t.wr(R.CONFIG, short_cfg(rng).word() | 0xC)    # cfg_bad
        c = R.Cfg(n=8, div=20, setup=2, hold=2)
        await t.wr(R.CONFIG, c.word())
        await t.tx(rng.getrandbits(32))
        await t.wr(R.CONFIG, c.word())                       # cfg_busy
        await t.drain_rx()
        await t.wr(R.CONFIG, R.Cfg(div=0).word())
        for _ in range(16):
            await t.tx(rng.getrandbits(32))
        await t.wait_idle()
        for _ in range(17):
            await t.tx(rng.getrandbits(32))                  # 第 17 个被丢：tx_overflow
        await t.rd(R.ERR)
        for _ in range(3):
            await t.wr(R.ERR, rng.getrandbits(4) | (rng.getrandbits(60) << 4))
            await t.rd(R.ERR)
        await t.drain_rx()
        await t.wr(R.ERR, 0xF)
        await t.rd(R.ERR)

    # ---- 8. 未用索引读 0；只读和未用索引的写被忽略
    t.section = "未用索引与只读"
    for _ in range(200):
        a = rng.choice((rng.randint(0x0A, 0x7FFF), rng.randint(0x10000, 0x1FFFF)))
        if rng.random() < 0.5:
            await t.wr(a, rng.getrandbits(64))
        await t.rd(a)
    for a in (R.ID, R.STATUS, R.COUNTS, R.MEAS0, R.MEAS1, R.LEVELS, R.RX_DATA, 0x8123, R.WAIT_LO + 5):
        await t.wr(a, rng.getrandbits(64))
    for a in (R.ID, R.CONFIG, R.STATUS, R.ERR, R.COUNTS, R.MEAS0, R.MEAS1, R.LEVELS):
        await t.rd(a)

    # ---- 9. 随机访问
    t.section = "随机访问"
    for i in range(N_RANDOM_OPS):
        x = rng.random()
        gap = rng.choice((0, 0, 0, 1, 2, 5)) if rng.random() < 0.97 else rng.randint(20, 400)
        if x < 0.30:
            await t.tx(rng.getrandbits(32), gap)
        elif x < 0.50:
            await t.rd(R.RX_DATA if rng.random() < 0.5 else rng.randint(R.RX_ALIAS_LO, R.RX_ALIAS_HI), gap)
        elif x < 0.72:
            await t.rd(rng.choice((R.STATUS, R.STATUS, R.LEVELS, R.ERR, R.COUNTS, R.MEAS0, R.MEAS1, R.CONFIG)), gap)
        elif x < 0.76:
            await t.rd(rng.randint(R.WAIT_LO, R.WAIT_HI), gap)
        elif x < 0.86:
            w = short_cfg(rng).word()
            if rng.random() < 0.15:
                w = rng.choice((w | 0xC, w & ~(0xFF << 16), w & ~(0xFF << 24)))
            await t.wr(R.CONFIG, w, gap)
        elif x < 0.90:
            await t.wr(R.ERR, rng.getrandbits(4), gap)
        else:
            await t.rd(rng.choice((R.ID, 0x0B, 0x1FF00, 0x10000)), gap)
    await t.drain_rx()
    await t.rd(R.STATUS)
    await t.rd(R.COUNTS)
    t.section = "空闲 WAIT"
    for _ in range(8):                      # 不忙时 WAIT 立即应答（k=0，延迟 1 拍）
        await t.rd(rng.randint(R.WAIT_LO, R.WAIT_HI), gap=rng.choice((0, 1)))

    need = ["busy=0", "busy=1", "tx_empty=0", "tx_empty=1", "tx_full=0", "tx_full=1", "rx_empty=0", "rx_empty=1",
            "rx_full=0", "rx_full=1", "core_busy=0", "core_busy=1", "path=0", "path=1",
            "wait_k960", "wait_k0", "wait_early", "tx_dropped"]
    missing = [k for k in need if t.cov.get(k, 0) < 5]
    assert not missing, f"覆盖不足：{missing}；{t.cov}"
    assert bus.max_latency <= 961, f"最大读延迟 {bus.max_latency} 拍，超过 961（R-7）"
    METRICS["frames"] = t.m.frames_done
    METRICS["accesses"] = t.ops
    METRICS["max_read_latency_cycles"] = bus.max_latency
    dut._log.info(f"STATUS：{t.ops} 次访问逐拍一致，{t.m.frames_done} 帧；覆盖 {t.cov}；"
                  f"读延迟 {sorted(bus.lat_hist.items())[:3]}… 最大 {bus.max_latency}")
