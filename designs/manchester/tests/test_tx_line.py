"""TX_LINE：u_core（manchester_core）的发送线逐拍检查（spec §4）。

每一拍比对 tx_line、tx_active、tx_half（tx_active=1 时）、tx_ready 与 §4 的规定。
做法：输入按计划在沿后 2 ns 驱动（Timer 跳过平坦段），各输出的每次变化连同所在的沿记下来，最后在 Python 里
逐拍重建“沿 e 之后的值”，与 §4 逐拍比较。这与每拍采样等价（输出在两沿之间只在沿上或输入变化时变化），但快得多。
tx_byte 由“见到 tx_pop 后 1..3 拍内换下一个字节”的 FWFT 模型给出，§4 不保证的拍（沿 a+1..a+3、P_j+1..P_j+d−1）
给乱码；tx_pop 每字节恰好一拍、P_0 ≥ a+4、P_{j+1} ≥ P_j+8、帧外不出现。帧之间 tx_start 一直为 1（最小间隔）或随机空闲；
忙时的 tx_start 脉冲和乱码的 tx_div/tx_len 必须被忽略。
"""
import random

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge, Timer

import mc_model as m
from mc_tb import Tb, now_ps

TOP = "manchester_core"


def plan_frames(rng):
    P = []

    def add(D, data, held=None, gap=None):
        held = rng.random() < 0.5 if held is None else held
        P.append(dict(D=D, data=list(data), gap=0 if held else (rng.randint(1, 40) if gap is None else gap), held=held))

    add(16, [0xA5], held=False, gap=5)
    add(16, [0x00, 0xFF], held=True)
    add(17, [0x01], held=True)
    add(17, [rng.randrange(256) for _ in range(3)])
    for D, n in ((18, 5), (19, 4), (20, 7), (31, 2), (32, 2), (33, 3)):
        add(D, [rng.randrange(256) for _ in range(n)])
    add(16, [rng.randrange(256) for _ in range(1024)], held=True)
    add(17, [rng.randrange(256) for _ in range(1024)], held=True)
    add(16, [0xFF] * 64, held=True)
    add(17, [0x00] * 64, held=False)
    add(100, [0x80, 0x7F], held=False)
    add(101, [rng.randrange(256)], held=True)
    add(999, [rng.randrange(256)], held=False)
    add(4096, [0x3C, 0xC3], held=True)
    add(65535, [0x5A], held=True)
    add(65534, [0xA5], held=True)
    add(16, [0xC3], held=True)          # 紧跟 DIV 65534 帧的 3·D 空闲尾
    for _ in range(8):
        add(rng.randint(16, 64), [rng.randrange(256) for _ in range(rng.randint(1, 16))])
    return P


class ChangeLog:
    def __init__(self, tb, sig):
        self.tb, self.sig, self.ch = tb, sig, []

    async def run(self):
        await ReadOnly()
        self.ch.append((self.tb.edge(), int(self.sig.value)))
        while True:
            await self.sig.value_change
            await ReadOnly()
            self.ch.append((self.tb.edge(), int(self.sig.value)))

    def iter_after(self, e0, e1):
        """逐沿给出沿 e 之后的值（e0..e1）。"""
        ch = self.ch
        p = 0
        v = ch[0][1]
        for e in range(e0, e1 + 1):
            while p < len(ch) and ch[p][0] <= e:
                v = ch[p][1]
                p += 1
            yield v


async def at_sample(tb, s):
    """等到沿 s−1 之后 2 ns：这时驱动的值在沿 s 被采到。"""
    target = tb.t0 + ((s - 1) * 10 + 2) * 1000
    dt = target - now_ps()
    assert dt > 0, f"测试内部错误：沿 {s} 的驱动时刻已过"
    await Timer(dt, unit="ps")


@cocotb.test()
async def test_tx_line(dut):
    rng = random.Random(random.getrandbits(64))
    rng_in = random.Random(rng.getrandbits(64))
    rng_sup = random.Random(rng.getrandbits(64))
    tb = Tb(dut)
    dut.rst_n.value = 1
    dut.tx_start.value = 0
    dut.tx_div.value = 16
    dut.tx_len.value = 1
    dut.tx_byte.value = 0
    dut.rx_line.value = 0
    dut.rx_div.value = 16
    await tb.start()
    await tb.reset(5)
    e_s = tb.edge()

    frames = plan_frames(rng)
    a = e_s + 6
    for f in frames:            # f["gap"]：本帧之前的空闲（held 帧为 0：上一帧 tx_ready 一回到 1 就被接受）
        a += f["gap"]
        f["a"] = a
        f["bits"] = m.frame_bits(f["data"])
        f["B"] = len(f["bits"])
        f["S"] = a + 1
        f["lo"] = (a, a + (f["B"] + 3) * f["D"] - 2)        # 这些沿之后 tx_ready 为 0
        a = a + (f["B"] + 3) * f["D"]
    e_end = a + 40

    # ---- 输入计划：(采样沿, {信号: 值})
    sched = []
    for i, f in enumerate(frames):
        sched.append((f["a"], {"tx_start": 1, "tx_div": f["D"], "tx_len": len(f["data"])}))
        b0, b1 = f["a"] + 1, f["lo"][1] + 1                  # 这些沿采到 tx_ready=0
        nxt_held = i + 1 < len(frames) and frames[i + 1]["held"]
        g = {"tx_start": 1 if nxt_held else 0, "tx_div": rng_in.randint(16, 65535), "tx_len": rng_in.randint(1, 1024)}
        sched.append((b0, g))
        for _ in range(4):                                    # 忙时改乱码的 D/N，以及（非 held）tx_start 脉冲
            s = rng_in.randint(b0 + 1, b1 - 3)
            sched.append((s, {"tx_div": rng_in.randint(16, 65535), "tx_len": rng_in.randint(1, 1024)}))
            if not nxt_held:
                sched.append((s, {"tx_start": 1}))
                sched.append((s + rng_in.randint(1, 2), {"tx_start": 0}))
        if not nxt_held:
            sched.append((b1 + 1, {"tx_start": 0}))
    merged = {}
    for s, vals in sorted(sched, key=lambda x: x[0]):
        merged.setdefault(s, {}).update(vals)

    async def drive_inputs():
        for s, vals in sorted(merged.items()):
            await at_sample(tb, s)
            for k, v in vals.items():
                getattr(dut, k).value = v

    async def drive_seq(seq):
        for s, v in seq:
            await at_sample(tb, s)
            dut.tx_byte.value = v

    def frame_of(P):
        for i, f in enumerate(frames):
            if f["a"] < P <= f["lo"][1] + 1:
                return i
        return None

    async def pop_watcher():
        """每个 tx_pop：沿 P 取走第 j 字节；P+1..P+d−1 给乱码，P+d 起给第 j+1 字节（d = 1..3）。"""
        cnt = [0] * len(frames)
        while True:
            await RisingEdge(dut.tx_pop)
            await ReadOnly()
            while True:
                P = tb.edge() + 1
                i = frame_of(P)
                d = rng_sup.randint(1, 3)
                if i is not None:
                    j = cnt[i]
                    cnt[i] += 1
                    data = frames[i]["data"]
                    nxt = data[j + 1] if j + 1 < len(data) else rng_sup.randrange(256)
                else:
                    nxt = rng_sup.randrange(256)
                seq = [(s, rng_sup.randrange(256)) for s in range(P + 1, P + d)] + [(P + d, nxt)]
                cocotb.start_soon(drive_seq(seq))
                await RisingEdge(dut.clk)
                await ReadOnly()
                if int(dut.tx_pop.value) != 1:
                    break

    logs = {n: ChangeLog(tb, getattr(dut, n)) for n in ("tx_line", "tx_active", "tx_half", "tx_ready", "tx_pop")}
    for lg in logs.values():
        cocotb.start_soon(lg.run())
    cocotb.start_soon(drive_inputs())
    for f in frames:            # 沿 a+1..a+3 乱码，a+4 起第 0 字节
        cocotb.start_soon(drive_seq([(f["a"] + 1, rng_sup.randrange(256)), (f["a"] + 4, f["data"][0])]))
    cocotb.start_soon(pop_watcher())
    await Timer((e_end - tb.edge()) * 10, unit="ns")
    await RisingEdge(dut.clk)

    # ---- 逐拍比较
    its = {n: lg.iter_after(e_s, e_end) for n, lg in logs.items()}
    fi = 0
    fp = 0
    pops = [[] for _ in frames]
    for e in range(e_s, e_end + 1):
        line, act, half, rdy, pop = (next(its[n]) for n in ("tx_line", "tx_active", "tx_half", "tx_ready", "tx_pop"))
        while fi + 1 < len(frames) and e >= frames[fi + 1]["a"]:
            fi += 1
        f = frames[fi]
        t = e - f["S"]
        if 0 <= t < f["B"] * f["D"]:
            k, w = divmod(t, f["D"])
            if w < f["D"] // 2:
                w_act, w_line, w_half = 1, 1 - f["bits"][k], 2 * k
            else:
                w_act, w_line, w_half = 1, f["bits"][k], 2 * k + 1
        else:
            w_act, w_line, w_half = 0, 0, None
        lo = (f["lo"][0] <= e <= f["lo"][1]) or (fi > 0 and frames[fi - 1]["lo"][0] <= e <= frames[fi - 1]["lo"][1])
        w_rdy = 0 if lo else 1
        if line != w_line or act != w_act or (w_act and half != w_half) or rdy != w_rdy:
            where = f"沿 {e} 之后（帧 {fi}，D={f['D']}，N={len(f['data'])}，接受沿 a={f['a']}，t=e−S={t}"
            if w_act:
                k, w = divmod(t, f["D"])
                where += f"，位 {k} 的第 {w} 拍，H0={f['D'] // 2}"
            where += "）"
            raise AssertionError(
                f"{where}：tx_line={line} tx_active={act} tx_half={half} tx_ready={rdy}；"
                f"期望 tx_line={w_line} tx_active={w_act} tx_half={w_half} tx_ready={w_rdy}"
                f"（tx_ready 应在沿 a…a+(B+3)D−2={f['lo'][1]} 之后为 0）")
        if pop:
            P = e + 1
            while fp + 1 < len(frames) and P > frames[fp + 1]["a"]:
                fp += 1
            g = frames[fp]
            assert g["a"] < P <= g["lo"][1] + 1, f"沿 {e} 之后 tx_pop=1，但此时没有正在发送的帧（最近的接受沿 {g['a']}）"
            pl = pops[fp]
            assert len(pl) < len(g["data"]), f"帧 {fp}（N={len(g['data'])}）在沿 {e} 之后出现第 {len(pl) + 1} 个 tx_pop，多于 N"
            if not pl:
                assert P >= g["a"] + 4, f"帧 {fp} 的第一个取字节沿 P_0={P} 早于 a+4={g['a'] + 4}（§4）"
            else:
                assert P >= pl[-1] + 8, f"帧 {fp} 的 P_{len(pl)}={P} 与上一个 {pl[-1]} 相隔不足 8 拍（§4，tx_pop 每字节一拍）"
            pl.append(P)
    for i, f in enumerate(frames):
        assert len(pops[i]) == len(f["data"]), f"帧 {i}（D={f['D']}，N={len(f['data'])}）共 {len(pops[i])} 个 tx_pop，期望 N 个"
    dut._log.info(f"TX_LINE：{len(frames)} 帧，逐拍比较沿 {e_s}..{e_end}（{e_end - e_s + 1} 拍）")
