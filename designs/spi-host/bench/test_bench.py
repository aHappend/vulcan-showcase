# Builder 的自测（不作证据）：spi_host 顶层，经寄存器总线跑随机帧，
# 并在 u_spi 引脚上按 spec P-2..P-8 逐拍比较期望波形（读内部信号，只在 bench 里这样做）。
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "spi_host"

A_ID, A_CFG, A_TX, A_RX, A_ST, A_ERR, A_CNT, A_M0, A_M1, A_LVL = range(10)
A_WAIT = 0x20000
NB = {0: 8, 1: 16, 2: 32}


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.max_lat = 0

    async def write(self, addr, data):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await RisingEdge(d.clk)
        d.reg_write.value = 0
        for _ in range(2):
            await RisingEdge(d.clk)

    async def read(self, addr):
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await RisingEdge(d.clk)
        d.reg_read.value = 0
        lat = 1
        while True:
            await ReadOnly()
            if int(d.reg_rvalid.value):
                v = int(d.reg_rdata.value)
                break
            await RisingEdge(d.clk)
            lat += 1
            assert lat < 1100, "read timeout"
        self.max_lat = max(self.max_lat, lat)
        await RisingEdge(d.clk)
        for _ in range(2):
            await RisingEdge(d.clk)
        return v, lat


def cfg_word(c):
    return (c["cpol"] | c["cpha"] << 1 | c["len"] << 2 | c["lsb"] << 4 | c["path"] << 5 | c["cs"] << 6
            | c["div"] << 8 | c["s"] << 16 | c["h"] << 24)


def bit_j(data, j, n, lsb):
    return (data >> (j if lsb else n - 1 - j)) & 1


class PinMon:
    """逐拍比较 u_spi 的 sck/mosi/cs_n/rx_valid 与按 P- 规则算出的期望值。"""

    def __init__(self, dut):
        self.dut = dut
        self.q = []          # (cfg, data) 按写入顺序
        self.frames = 0
        self.errors = []
        self.cur = None

    async def run(self):
        d = self.dut
        t = 0
        prev_cs = 0xF
        cur = None
        while True:
            await RisingEdge(d.clk)
            await ReadOnly()
            t += 1
            u = d.u_spi
            sck, mosi, cs = int(u.sck.value), int(u.mosi.value), int(u.cs_n.value)
            rxv = int(u.rx_valid.value)
            if cur is None and prev_cs == 0xF and cs != 0xF:
                c, data = self.q.pop(0)
                n = NB[c["len"]]
                D = c["div"] + 1
                cur = dict(c=c, data=data, e0=t, n=n, D=D,
                           T=[t + c["s"] + k * D for k in range(2 * n)])
                cur["eend"] = cur["T"][-1] + c["h"]
            if cur is not None:
                c, T, e0, n = cur["c"], cur["T"], cur["e0"], cur["n"]
                if t < cur["eend"]:
                    nk = sum(1 for x in T if x <= t)
                    exp_sck = c["cpol"] ^ (nk & 1)
                    exp_cs = 0xF & ~(1 << c["cs"])
                    if c["cpha"] == 0:
                        j = min(nk // 2, n - 1)
                        exp_mosi = bit_j(cur["data"], j, n, c["lsb"])
                    else:
                        if nk == 0:
                            exp_mosi = 0
                        else:
                            j = min((nk - 1) // 2, n - 1)
                            exp_mosi = bit_j(cur["data"], j, n, c["lsb"])
                    exp_rxv = 0
                else:
                    exp_sck, exp_cs, exp_mosi, exp_rxv = c["cpol"], 0xF, 0, 1
                got = (sck, cs, mosi, rxv)
                exp = (exp_sck, exp_cs, exp_mosi, exp_rxv)
                if got != exp and len(self.errors) < 20:
                    self.errors.append(f"t={t} e0={e0} rel={t - e0} cfg={c} got={got} exp={exp}")
                if t >= cur["eend"]:
                    cur = None
                    self.frames += 1
            elif rxv:
                self.errors.append(f"t={t} rx_valid outside frame")
            prev_cs = cs


def rand_cfg(rng, path):
    r = rng.random()
    if r < 0.6:
        div = rng.choice([0, 0, 1, 2, 3])
    elif r < 0.9:
        div = rng.randint(0, 20)
    else:
        div = rng.choice([255, rng.randint(0, 255)])
    return dict(cpol=rng.randint(0, 1), cpha=rng.randint(0, 1), len=rng.randint(0, 2),
                lsb=rng.randint(0, 1), path=path, cs=rng.randint(0, 3), div=div,
                s=rng.choice([1, 1, 2, 3, 255, rng.randint(1, 255)]),
                h=rng.choice([1, 1, 2, 3, 255, rng.randint(1, 255)]))


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(5):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    bus = Bus(dut)
    mon = PinMon(dut)
    cocotb.start_soon(mon.run())
    return bus, mon


@cocotb.test()
async def test_frames(dut):
    bus, mon = await setup(dut)
    rng = random.Random(1)
    v, _ = await bus.read(A_ID)
    assert v == 0x5350494800000001, hex(v)
    v, _ = await bus.read(A_CFG)
    assert v == 0x01010000, hex(v)
    v, _ = await bus.read(A_ST)
    assert v == 0xA, hex(v)
    m = 0
    path = 0
    nframes = 400
    for i in range(nframes):
        if i % 40 == 0:
            newpath = rng.randint(0, 1)
        else:
            newpath = path
        c = rand_cfg(rng, newpath)
        if newpath != path:
            m = 0
        path = newpath
        await bus.write(A_CFG, cfg_word(c))
        n = NB[c["len"]]
        data = rng.getrandbits(32)
        mon.q.append((c, data))
        await bus.write(A_TX, data | (rng.getrandbits(32) << 32))
        # 等帧完成
        for _ in range(40):
            v, lat = await bus.read(A_WAIT + rng.randint(0, 0x1FFFF))
            if not (v & 1):
                break
        else:
            assert False, "never idle"
        mask = (1 << n) - 1
        if path == 0:
            exp = data & mask
        else:
            exp = m & mask
            m = data & mask
        v, _ = await bus.read(A_RX if rng.random() < 0.5 else 0x8000 + rng.randint(0, 0x7FFF))
        assert v == (1 << 32) | exp, f"frame {i} cfg={c} data={data:08x} got={v:x} exp={exp:x}"
        m0, _ = await bus.read(A_M0)
        m1, _ = await bus.read(A_M1)
        D = c["div"] + 1
        assert m0 == (2 * n) << 32 | (2 * D) << 16 | (2 * D), f"frame {i} meas0 {m0:x} cfg={c}"
        assert m1 == (1 << c["cs"]) << 32 | c["h"] << 16 | c["s"], f"frame {i} meas1 {m1:x} cfg={c}"
        e, _ = await bus.read(A_ERR)
        assert e == 0, f"err {e:x}"
        cn, _ = await bus.read(A_CNT)
        assert cn == ((i + 1) << 32 | (i + 1)), f"counts {cn:x}"
        assert not mon.errors, "\n".join(mon.errors)
    assert mon.frames == nframes
    dut._log.info(f"frames {nframes}, max read latency {bus.max_lat}")


@cocotb.test()
async def test_status_wait(dut):
    bus, mon = await setup(dut)
    rng = random.Random(2)
    # 慢帧：WAIT 应恰好 960（加 reg_read 那一拍：961）
    c = dict(cpol=0, cpha=0, len=2, lsb=0, path=0, cs=1, div=255, s=255, h=255)
    await bus.write(A_CFG, cfg_word(c))
    mon.q.append((c, 0x12345678))
    await bus.write(A_TX, 0x12345678)
    v, lat = await bus.read(A_WAIT)
    assert v & 1 and lat == 961, f"wait {v:x} lat {lat}"
    # 忙时写 CONFIG 被忽略
    await bus.write(A_CFG, 0x01010004)
    e, _ = await bus.read(A_ERR)
    assert e == 1, hex(e)
    v, _ = await bus.read(A_CFG)
    assert v == cfg_word(c), hex(v)
    await bus.write(A_ERR, 1)
    for _ in range(30):
        v, lat = await bus.read(A_WAIT)
        if not v & 1:
            break
    assert lat < 961
    v, _ = await bus.read(A_RX)
    assert v == (1 << 32) | 0x12345678, hex(v)
    # 非法 CONFIG 被拒
    await bus.write(A_CFG, 0x0101000C)
    await bus.write(A_CFG, 0x00010000)
    await bus.write(A_CFG, 0x01000000)
    e, _ = await bus.read(A_ERR)
    assert e == 2, hex(e)
    await bus.write(A_ERR, 0xF)
    # 空 RX 读
    v, _ = await bus.read(A_RX)
    assert v == 0
    e, _ = await bus.read(A_ERR)
    assert e == 8, hex(e)
    await bus.write(A_ERR, 0xF)
    # 顺序：写 20 帧（TX 16 满后丢 4），RX 16 满后阻塞
    c = dict(cpol=1, cpha=1, len=0, lsb=1, path=0, cs=3, div=0, s=1, h=1)
    await bus.write(A_CFG, cfg_word(c))
    words = [rng.getrandbits(8) for _ in range(40)]
    k = 0
    while True:
        mon.q.append((c, words[k]))
        await bus.write(A_TX, words[k])
        k += 1
        for _ in range(60):
            await RisingEdge(dut.clk)
        lv, _ = await bus.read(A_LVL)
        if lv == (16 << 8 | 16):
            break
        assert k < 40
    assert k == 32
    await bus.write(A_TX, 0xEE)
    e, _ = await bus.read(A_ERR)
    assert e == 4, hex(e)
    st, _ = await bus.read(A_ST)
    lv, _ = await bus.read(A_LVL)
    assert st & 0x1F == 0x15 and lv == (16 << 8 | 16), f"st {st:x} lv {lv:x}"
    for i in range(k):
        v, _ = await bus.read(A_RX)
        assert v == (1 << 32) | words[i], f"{i}: {v:x} {words[i]:x}"
        for _ in range(30):
            await RisingEdge(dut.clk)
    for _ in range(50):
        await RisingEdge(dut.clk)
    st, _ = await bus.read(A_ST)
    assert st == 0xA, hex(st)
    assert not mon.errors, "\n".join(mon.errors)
