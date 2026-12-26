"""RX_TOL：u_core（manchester_core）的接收端在对端位速率偏差 ±5% 内逐位收对（spec §5）。

对端按 §5.1：位时间 P = D/(1+ε)，帧从实数时刻 t0（随机相位）开始，理想时刻 t 的跳变在沿 ⌈t⌉ 被采到；
背靠背帧的间隔取最小的 3P。每帧检查：各字节逐位相同、rx_frame_len = N、rx_frame_resid = 0、rx_invalid 恒为 0；
另查各判定出现在端口上的沿与 §5.3 判定沿之差是一个 0..9 的常数（§5.4：Lr−1 加同步级数），字节在本帧 rx_frame_end 之前，字节脉冲时 rx_busy = 1。
"""
import random
from fractions import Fraction as F

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge, Timer

import mc_model as m
from mc_tb import Tb, now_ps

TOP = "manchester_core"

EPS = [F(-1, 20), F(0), F(1, 20)]
EPS_NAME = {F(-1, 20): "-5%", F(0): "0", F(1, 20): "+5%"}


def plan(rng):
    ph = []
    rb = lambda n: [rng.randrange(256) for _ in range(n)]  # noqa: E731
    for D in (16, 17):
        for eps in EPS:
            frames = [rb(1024)]
            frames += [[0x00], [0xFF], [0x55], [0xAA], rb(2), rb(3), [0x00] * 4, [0xFF] * 4]
            frames += [rb(1024), [0xFF] * 1024, [0x00] * 1024]
            frames += [rb(rng.randint(1, 40)) for _ in range(6)]
            ph.append((D, eps, frames))
    for D in (16, 17):
        for eps in (F(-1, 20), F(1, 20)):
            ph.append((D, eps, [[b] for b in range(256)]))
    for D in (18, 19, 20, 23, 32, 33, 64, 100, 101, 1000):
        eps = rng.choice(EPS + [F(rng.randint(-5000, 5000), 100000)])
        ph.append((D, eps, [rb(rng.randint(1, 24)) for _ in range(3)] + [[0x00], [0xFF]]))
    for eps in EPS:
        ph.append((65535, eps, [rb(1), rb(2)]))
    return ph


@cocotb.test()
async def test_rx_tol(dut):
    rng = random.Random(random.getrandbits(64))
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

    ev = []   # (沿, 种类, 值)

    async def watch_bytes():
        await ReadOnly()
        prev = -9
        while True:
            if int(dut.rx_byte_valid.value) == 1:
                e = tb.edge()
                assert e - prev > 1, f"rx_byte_valid 在沿 {prev} 和 {e} 之后连续为 1（应是一拍脉冲，字节至少相隔 8 位）"
                prev = e
                ev.append((e, "byte", int(dut.rx_byte.value), int(dut.rx_busy.value)))
                await RisingEdge(dut.clk)
                await ReadOnly()
            else:
                await RisingEdge(dut.rx_byte_valid)
                await ReadOnly()

    async def watch_end():
        await ReadOnly()
        prev = -9
        while True:
            if int(dut.rx_frame_end.value) == 1:
                e = tb.edge()
                assert e - prev > 1, f"rx_frame_end 在沿 {prev} 和 {e} 之后连续为 1（应是一拍脉冲）"
                prev = e
                ev.append((e, "end", (int(dut.rx_frame_len.value), int(dut.rx_frame_resid.value)),
                           int(dut.rx_busy.value)))
                await RisingEdge(dut.clk)
                await ReadOnly()
            else:
                await RisingEdge(dut.rx_frame_end)
                await ReadOnly()

    async def watch_inv():
        await ReadOnly()
        while True:
            v = int(dut.rx_invalid.value)
            assert v == 0, f"沿 {tb.edge()} 之后 rx_invalid={v}：RX_TOL 的对端帧都是有效帧，无效码元必须为 0"
            await dut.rx_invalid.value_change
            await ReadOnly()

    for w in (watch_bytes, watch_end, watch_inv):
        cocotb.start_soon(w())

    # 复位之后：没有帧、rx_busy = 0
    await tb.skip(4)
    await ReadOnly()
    assert int(dut.rx_busy.value) == 0, f"复位后沿 {tb.edge()} rx_busy={int(dut.rx_busy.value)}，期望 0"
    await RisingEdge(dut.clk)

    lat = None
    total_frames = 0
    for pi, (D, eps, frames) in enumerate(plan(rng)):
        e0 = tb.edge()
        dut.rx_div.value = D
        P = F(D) / (1 + eps)
        t = F(e0 + 20) + F(rng.randrange(10 ** 6), 10 ** 6)
        trans = []
        for data in frames:
            tr, tend = m.peer_trans(data, P, t)
            trans += tr
            t = tend + 3 * P
        rx = m.Receiver(D)
        rx.feed(trans)
        mf = rx.finish()
        assert [f["bytes"] for f in mf] == frames and rx.invalid == 0, "测试内部错误：参考模型没有收对对端帧"
        mev = rx.events
        name = f"阶段 {pi}（D={D}，ε={EPS_NAME.get(eps, str(float(eps)))}，{len(frames)} 帧，背靠背间隔 3P）"

        n0 = len(ev)
        for edge, lvl in trans:
            target = tb.t0 + ((edge - 1) * 10 + 2) * 1000
            dt = target - now_ps()
            assert dt > 0, f"测试内部错误：跳变时刻已过（沿 {edge}）"
            await Timer(dt, unit="ps")
            dut.rx_line.value = lvl
        await RisingEdge(dut.clk)
        _T, _TI, E = m.thresholds(D)
        await tb.skip(max(0, trans[-1][0] + E + 40 - tb.edge()))

        got = ev[n0:]
        inv = [g for g in got if g[1] == "inv"]
        assert not inv, f"{name}：rx_invalid 出现非 0（第一个在沿 {inv[0][0]}，值 {inv[0][2]}），有效帧要求 0"
        ends = [g for g in got if g[1] == "end"]
        assert len(ends) == len(frames), f"{name}：收到 {len(ends)} 个 rx_frame_end，期望 {len(frames)}"
        fb, cur = [], []
        for g in got:
            if g[1] == "byte":
                assert g[3] == 1, f"{name}：沿 {g[0]} 的 rx_byte_valid 时 rx_busy=0（§5.4）"
                cur.append(g[2])
            elif g[1] == "end":
                fb.append((cur, g[2], g[0], g[3]))
                cur = []
        assert not cur, f"{name}：最后一个 rx_frame_end 之后还有 {len(cur)} 个字节"
        for i, (data, (bs, (n, r), ee, busy)) in enumerate(zip(frames, fb)):
            assert busy == 1, f"{name} 第 {i} 帧：rx_frame_end 那一拍（沿 {ee}）rx_busy=0（§5.4：这一拍仍为 1）"
            if bs != data:
                j = next((j for j, (x, y) in enumerate(zip(bs, data)) if x != y), min(len(bs), len(data)))
                gv = f"0x{bs[j]:02x}" if j < len(bs) else "无"
                wv = f"0x{data[j]:02x}" if j < len(data) else "无"
                raise AssertionError(f"{name} 第 {i} 帧（N={len(data)}）：收到 {len(bs)} 字节，第 {j} 字节 {gv}，期望 {wv}")
            assert n == len(data), f"{name} 第 {i} 帧：rx_frame_len={n}，期望 {len(data)}"
            assert r == 0, f"{name} 第 {i} 帧：rx_frame_resid={r}，期望 0"
        # 判定到端口的延迟：常数（§5.4，含 0..2 级同步）
        mk = [(x[0], x[1]) for x in mev if x[1] in ("byte", "end")]
        gk = [(g[0], g[1]) for g in got if g[1] in ("byte", "end")]
        for (me, mkind), (ge, gkind) in zip(mk, gk):
            d = ge - me
            if lat is None:
                lat = d
                assert 0 <= lat <= 9, (f"{name}：判定沿 {me} 的 {mkind} 在沿 {ge} 之后才出现在端口上（相差 {lat}）；"
                                       f"§5.4 的 Lr 1..8 加 0..2 级同步，相差应在 0..9（相差 0 即 Lr=1、无同步）")
            assert d == lat, (f"{name}：判定沿 {me} 的 {mkind} 在沿 {ge} 之后出现，延迟 {d} 拍；"
                              f"此前的判定都是 {lat} 拍（§5.4 要求固定延迟）")
        total_frames += len(frames)

    await ReadOnly()
    assert int(dut.rx_busy.value) == 0, f"全部帧结束后沿 {tb.edge()} rx_busy=1，期望 0"
    dut._log.info(f"RX_TOL：{total_frames} 帧全部收对，判定到端口延迟 {lat} 拍")
