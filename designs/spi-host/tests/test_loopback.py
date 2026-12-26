"""LOOPBACK：spi_host 顶层经寄存器总线打开回环（CONFIG.path=0），≥1 万帧随机配置，
每帧读回的数据与参考模型逐位相同（= 本帧发出的低 N 位，高位 0）。

先跑 384 帧端点（DIV 0/1/2/255 × S/H 1/255 × 四模式 × 三帧长 × 两位序，四路片选），再随机。
帧成串写入 TX FIFO（1..16 帧一串，同一配置），用 WAIT 读等完成，再按顺序读回。
发送字的高位 [31:N] 和 TX_DATA/CONFIG 写的 [63:32] 都填随机数，检查只取低 N 位。
"""

import random

import cocotb

import spi_ref as R
from spi_bus import Bus
from host_common import (rand_cfg, endpoint_cfgs, burst_size, send_burst, wait_idle, read_rx)

METRICS = {}
N_FRAMES = 10000


@cocotb.test()
async def test_loopback(dut):
    rng = random.Random(0x10_0BAC)
    bus = Bus(dut)
    await bus.start()
    await bus.reset()
    fm = R.FrameModel()
    _, _, idv = await bus.read(R.ID, what="ID")
    assert idv == R.ID_VALUE, f"ID 读到 {idv:#x}，应为 {R.ID_VALUE:#x}"

    queue = endpoint_cfgs(0)
    # DIV 0..255 逐值扫一遍（其余配置随机），保证顶层也覆盖 DIV 全范围
    for d in range(256):
        c = rand_cfg(rng, 0)
        c.div = d
        queue.append(c)
    n_directed = len(queue)
    frames = 0
    bursts = 0
    cover = {"div": set(), "mode": set(), "n": set(), "lsb": set(), "cs": set()}
    while frames < N_FRAMES + n_directed:
        if queue:
            cfg = queue.pop(0)
            b = 1
        else:
            cfg = rand_cfg(rng, 0)
            b = burst_size(rng)
        words = [rng.getrandbits(32) for _ in range(b)]
        cycles = await send_burst(bus, rng, cfg, words)
        what = f"第 {frames} 帧起的一串 {b} 帧 {cfg}"
        await wait_idle(bus, rng, cycles, what)
        for i, w in enumerate(words):
            exp = fm.frame(cfg, w)
            got = await read_rx(bus, rng, f"第 {frames + i} 帧（{cfg}，tx={w:#010x}）")
            assert got == exp, (f"LOOPBACK 第 {frames + i} 帧（串内第 {i} 帧）{cfg} tx={w:#010x}：读回 {got:#010x}，"
                                f"参考模型 {exp:#010x}（低 {cfg.n} 位 = 本帧发出的数据）")
        frames += b
        bursts += 1
        cover["div"].add(cfg.div); cover["mode"].add(cfg.mode); cover["n"].add(cfg.n)
        cover["lsb"].add(cfg.lsb); cover["cs"].add(cfg.cs)
    assert len(cover["div"]) == 256, f"DIV 只覆盖了 {len(cover['div'])} 种值，应为 256"
    assert bus.max_latency <= 961, f"最大读延迟 {bus.max_latency} 拍，超过 961（R-7）"
    METRICS["frames"] = frames
    METRICS["bursts"] = bursts
    METRICS["div_values"] = len(cover["div"])
    METRICS["max_read_latency_cycles"] = bus.max_latency
    dut._log.info(f"LOOPBACK：{frames} 帧（{bursts} 串）逐位一致；DIV 覆盖 {len(cover['div'])} 种；"
                  f"读延迟分布 {dict(sorted(bus.lat_hist.items())[:5])}… 最大 {bus.max_latency}")
