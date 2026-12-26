"""ECHO：spi_host 顶层经寄存器总线选择从机模型（CONFIG.path=1），≥1 万个从机帧随机配置，
每帧收到的 = 上一从机帧所发数值的低 N 位（上一帧较短时高位 0），与参考模型（spi_ref.FrameModel）逐位相同。

覆盖（统计并断言）：复位后第一帧回 0（测试中途复位多次，复位前记忆值非 0）、path 0→1 后第一帧回 0
（中间夹回环帧，或连写 path=0、path=1 不发帧）、每串都重写相同 path（不清）、改模式/帧长/位序/片选不清、
帧长变长/变短/不变、位序改变、四路片选都应答；忙时写 CONFIG（path=0）被忽略、非法 CONFIG（path=0）被拒，
两者都不清记忆值（S-2、R-4）。帧成串（1..16 帧）写入，串内逐帧回显。
"""

import random

import cocotb

import spi_ref as R
from spi_bus import Bus
from host_common import (rand_cfg, endpoint_cfgs, burst_size, send_burst, wait_idle, read_rx)

METRICS = {}
N_SLAVE = 10000


@cocotb.test()
async def test_echo(dut):
    rng = random.Random(0xEC40)
    bus = Bus(dut)
    await bus.start()
    await bus.reset()
    fm = R.FrameModel()
    st = {k: 0 for k in ("slave", "loop", "echo", "zero_switch", "zero_reset", "longer", "shorter", "same",
                         "order_changed", "busy_kept", "bad_kept", "resets", "switch_noframe")}
    cs_seen = set()
    div_seen = set()
    chain = {"prev": None, "why": "reset"}   # 上一从机帧（清零后为 None）及清零原因
    frames = [0]

    async def burst(cfg, b, extra=None):
        words = [rng.getrandbits(32) for _ in range(b)]
        cycles = await send_burst(bus, rng, cfg, words)
        if extra == "busy":
            # 忙时写 path=0 的 CONFIG：应被忽略（R-4），不清 M
            bad = rand_cfg(rng, 0)
            await bus.write(R.CONFIG, bad.word(), gap=0)
            st["busy_kept"] += 1
        what = f"第 {frames[0]} 帧起的一串 {b} 帧 {cfg}"
        await wait_idle(bus, rng, cycles, what)
        for i, w in enumerate(words):
            exp = fm.frame(cfg, w)
            got = await read_rx(bus, rng, f"第 {frames[0]} 帧（{cfg}，tx={w:#010x}）")
            if cfg.path == 1:
                st["slave"] += 1
                cs_seen.add(cfg.cs)
                div_seen.add(cfg.div)
                p = chain["prev"]
                if p is None:
                    kind = f"{chain['why']}后的第一个从机帧（应回 0）"
                    st["zero_reset" if chain["why"] == "reset" else "zero_switch"] += 1
                else:
                    kind = (f"回显上一从机帧（上一帧 N={p[0]} {'lsb' if p[1] else 'msb'}-first "
                            f"tx={p[2]:#010x}）")
                    st["echo"] += 1
                    st["longer" if cfg.n > p[0] else "shorter" if cfg.n < p[0] else "same"] += 1
                    if cfg.lsb != p[1]:
                        st["order_changed"] += 1
                chain["prev"] = (cfg.n, cfg.lsb, w)
            else:
                st["loop"] += 1
                kind = "回环帧"
            assert got == exp, (f"ECHO 第 {frames[0]} 帧（{kind}）{cfg} tx={w:#010x}：读回 {got:#010x}，"
                                f"参考模型 {exp:#010x}")
            frames[0] += 1

    async def set_cfg_accepted(cfg):
        await bus.write(R.CONFIG, cfg.word())
        if cfg.path != fm.path:
            chain["prev"] = None
            chain["why"] = "path 0→1" if cfg.path == 1 else "path 1→0"
        fm.config_accepted(cfg.path)

    async def slave_burst(cfg, b, extra=None):
        # send_burst 写 CONFIG：path 未变（已是 1）时不清
        if fm.path != 1:
            if not (chain["prev"] is None and chain["why"] == "reset"):
                chain["why"] = "path 0→1"
            chain["prev"] = None
        fm.config_accepted(1)
        await burst(cfg, b, extra)

    # 1) 复位后第一帧（path 0→1，记忆值本来是 0）
    await slave_burst(rand_cfg(rng, 1), 3)
    # 2) 端点配置（384 帧，单帧），全在从机下
    for c in endpoint_cfgs(1):
        await slave_burst(c, 1)
    # 2b) DIV 0..255 逐值各一串（2 帧：第二帧回显第一帧），其余配置随机
    for d in range(256):
        c = rand_cfg(rng, 1)
        c.div = d
        await slave_burst(c, 2)
    # 3) 随机段
    while st["slave"] < N_SLAVE:
        seg = rng.randint(1, 30)
        for _ in range(seg):
            x = rng.random()
            extra = "busy" if x < 0.05 else None
            await slave_burst(rand_cfg(rng, 1), burst_size(rng), extra)
            if 0.05 <= x < 0.08:
                # 非法 CONFIG（path=0）：被拒，不清 M
                c = rand_cfg(rng, 0)
                w = c.word()
                k = rng.randint(0, 2)
                w = (w | 0xC) if k == 0 else (w & ~(0xFF << 16)) if k == 1 else (w & ~(0xFF << 24))
                await bus.write(R.CONFIG, w)
                st["bad_kept"] += 1
        # 段与段之间
        y = rng.random()
        if y < 0.55:
            # 回环帧 1..3 串：path 1→0 清，再回到从机 0→1 又清
            for _ in range(rng.randint(1, 3)):
                c = rand_cfg(rng, 0)
                if fm.path != 0:
                    chain["prev"] = None
                    chain["why"] = "path 1→0"
                fm.config_accepted(0)
                await burst(c, burst_size(rng))
        elif y < 0.85:
            # 连写 path=0、path=1，不发帧
            await set_cfg_accepted(rand_cfg(rng, 0))
            await set_cfg_accepted(rand_cfg(rng, 1))
            st["switch_noframe"] += 1
        elif y < 0.95 or st["resets"] >= 12:
            pass    # 不切换：下一段接着回显
        else:
            # 复位（记忆值此时一般非 0），之后 path=0，下一从机帧回 0
            await bus.reset()
            fm.reset()
            chain["prev"] = None
            chain["why"] = "reset"
            st["resets"] += 1
    # 收尾：确认最后状态
    _, _, stv = await bus.read(R.STATUS, what="STATUS")
    assert stv & 0x3F == 0x0A, f"最后 STATUS={stv:#x}，应不忙、TX 空、RX 空（低 6 位 0x0A）"

    for k, lo in (("slave", N_SLAVE), ("echo", 8000), ("zero_switch", 100), ("zero_reset", 3), ("longer", 1000),
                  ("shorter", 1000), ("same", 1000), ("order_changed", 1000), ("busy_kept", 50), ("bad_kept", 50)):
        assert st[k] >= lo, f"覆盖不足：{k}={st[k]}，至少 {lo}（{st}）"
    assert len(div_seen) == 256, f"从机帧只覆盖了 {len(div_seen)} 种 DIV，应为 256"
    METRICS["div_values"] = len(div_seen)
    assert cs_seen == {0, 1, 2, 3}, f"从机帧只用过片选 {sorted(cs_seen)}"
    assert bus.max_latency <= 961, f"最大读延迟 {bus.max_latency} 拍，超过 961（R-7）"
    METRICS["frames"] = st["slave"]
    METRICS["echo_frames"] = st["echo"]
    METRICS["zero_after_switch"] = st["zero_switch"]
    METRICS["zero_after_reset"] = st["zero_reset"]
    METRICS["loopback_frames"] = st["loop"]
    METRICS["max_read_latency_cycles"] = bus.max_latency
    dut._log.info(f"ECHO：{st}，片选 {sorted(cs_seen)}，最大读延迟 {bus.max_latency}")
