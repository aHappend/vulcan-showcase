"""MEASURE：每帧结束后从寄存器读出 u_spi 引脚上实测的 SCK 周期（最小、最大）、SCK 沿数、片选建立/保持拍数
和实际拉低的片选（MEAS0、MEAS1，spec M-2/M-3），与配置一致：
PER_MIN = PER_MAX = 2(DIV+1)，EDGES = 2N，SETUP = S，HOLD = H，CS_MASK = 1<<cs；COUNTS 的 FRAMES_DONE 和
MEAS_FRAMES 每帧各加 1。复位后、第一帧之前 MEAS0/MEAS1/COUNTS 读 0（与其后能失败的检查同在本测试里）。

端点 384 帧（DIV 0/1/2/255 × S/H 1/255 × 四模式 × 三帧长 × 两位序，片选轮换）+ 随机 3,000 帧；
回环和从机两条通路都走；一部分帧成串写入，MEAS 记录的是串里最后一帧（M-3），COUNTS 加串长。
"""

import random

import cocotb

import spi_ref as R
from spi_bus import Bus
from host_common import rand_cfg, endpoint_cfgs, burst_size, send_burst, wait_idle, read_rx

METRICS = {}
N_RANDOM = 3000


def decode_meas(m0, m1):
    return (f"PER_MIN={m0 & 0xFFFF} PER_MAX={(m0 >> 16) & 0xFFFF} EDGES={(m0 >> 32) & 0xFFFF} "
            f"[63:48]={m0 >> 48:#x}；SETUP={m1 & 0xFFFF} HOLD={(m1 >> 16) & 0xFFFF} CS_MASK={(m1 >> 32) & 0xF:#x} "
            f"其余={m1 & ~0xF_FFFF_FFFF:#x}")


@cocotb.test()
async def test_measure(dut):
    rng = random.Random(0x3EA5)
    bus = Bus(dut)
    await bus.start()
    await bus.reset()

    # 第一帧之前读 0（M-3）
    for idx, name in ((R.MEAS0, "MEAS0"), (R.MEAS1, "MEAS1"), (R.COUNTS, "COUNTS")):
        _, _, v = await bus.read(idx, what=name)
        assert v == 0, f"复位后第一帧之前 {name} 读到 {v:#x}，应为 0（M-3、R- 表复位值）"

    cfgs = [(c, 1) for c in endpoint_cfgs(0)]
    for i, (c, _) in enumerate(cfgs):
        c.path = i & 1
    for _ in range(N_RANDOM):
        c = rand_cfg(rng, rng.getrandbits(1))
        cfgs.append((c, burst_size(rng) if rng.random() < 0.3 else 1))
    done = 0
    frames = 0
    for k, (cfg, b) in enumerate(cfgs):
        words = [rng.getrandbits(32) for _ in range(b)]
        cycles = await send_burst(bus, rng, cfg, words)
        what = f"第 {k} 组（{b} 帧）{cfg}"
        await wait_idle(bus, rng, cycles, what)
        done += b
        frames += b
        m0w, m1w = R.meas_expect(cfg)
        _, _, m0 = await bus.read(R.MEAS0, what="MEAS0")
        _, _, m1 = await bus.read(R.MEAS1, what="MEAS1")
        _, _, cnt = await bus.read(R.COUNTS, what="COUNTS")
        assert (m0, m1) == (m0w, m1w), (
            f"MEASURE {what}：读出 {decode_meas(m0, m1)}；应为 {decode_meas(m0w, m1w)}"
            f"（周期 2(DIV+1)={2 * cfg.d}，沿数 2N={2 * cfg.n}，S={cfg.setup}，H={cfg.hold}，片选 {cfg.cs}）")
        cw = (done & 0xFFFFFFFF) | (done & 0xFFFFFFFF) << 32
        assert cnt == cw, (f"COUNTS {what}：读出 FRAMES_DONE={cnt & 0xFFFFFFFF} MEAS_FRAMES={cnt >> 32}，"
                           f"应都为 {done}")
        for _ in range(b):
            await read_rx(bus, rng, what)   # 排空 RX，免得满
    assert bus.max_latency <= 961, f"最大读延迟 {bus.max_latency} 拍，超过 961（R-7）"
    METRICS["frames"] = frames
    METRICS["groups_checked"] = len(cfgs)
    METRICS["max_read_latency_cycles"] = bus.max_latency
    dut._log.info(f"MEASURE：{len(cfgs)} 组 {frames} 帧的 MEAS0/MEAS1/COUNTS 与配置一致；最大读延迟 {bus.max_latency}")
