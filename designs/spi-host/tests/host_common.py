"""spi_host 顶层测试（LOOPBACK、ECHO、MEASURE）的公共部分：配置抽样、发帧、用 WAIT 等帧完成、读 RX。

只经寄存器总线（spi_bus.Bus）。等待都有上限：WAIT 读的次数按 R-9 的 F 算（每次最多挂 960 拍）。
"""

import random

import spi_ref as R


def rand_div(rng):
    x = rng.random()
    if x < 0.35:
        return rng.randint(0, 255)
    if x < 0.70:
        return rng.randint(0, 7)
    return rng.randint(8, 63)


def rand_sh(rng):
    x = rng.random()
    if x < 0.40:
        return rng.randint(1, 4)
    if x < 0.70:
        return rng.randint(5, 32)
    return rng.randint(1, 255)


def rand_cfg(rng, path):
    return R.Cfg(cpol=rng.getrandbits(1), cpha=rng.getrandbits(1), n=rng.choice((8, 16, 32)),
                 lsb=rng.getrandbits(1), path=path, cs=rng.randint(0, 3), div=rand_div(rng),
                 setup=rand_sh(rng), hold=rand_sh(rng))


def endpoint_cfgs(path):
    """DIV 0/1/2/255 × 四模式 × 三帧长 × 两位序 × (S,H) ∈ {1,255}²，片选轮换：384 个。"""
    out = []
    i = 0
    for div in (0, 1, 2, 255):
        for mode in range(4):
            for n in (8, 16, 32):
                for lsb in (0, 1):
                    for s, h in ((1, 1), (1, 255), (255, 1), (255, 255)):
                        out.append(R.Cfg(cpol=mode >> 1, cpha=mode & 1, n=n, lsb=lsb, path=path,
                                         cs=i % 4, div=div, setup=s, hold=h))
                        i += 1
    return out


def burst_size(rng):
    x = rng.random()
    if x < 0.6:
        return 1
    if x < 0.85:
        return rng.randint(2, 4)
    return rng.randint(5, 16)


def rx_index(rng):
    return R.RX_DATA if rng.random() < 0.5 else rng.randint(R.RX_ALIAS_LO, R.RX_ALIAS_HI)


def wait_index(rng):
    return rng.randint(R.WAIT_LO, R.WAIT_HI)


async def wait_idle(bus, rng, cycles, what):
    """用 WAIT 读等到 STATUS.busy=0；cycles 是预计的帧拍数。返回最后的 STATUS 值。"""
    limit = -(-cycles // R.WAIT_MAX) + 3
    st = None
    for i in range(limit):
        s, e, st = await bus.read(wait_index(rng), what="WAIT")
        if (st & 1) == 0:
            return st
    raise AssertionError(f"{what}：{limit} 次 WAIT（每次最多挂 {R.WAIT_MAX} 拍）之后 STATUS={st:#x} 仍忙，"
                         f"预计 {cycles} 拍内完成（R-9）")


async def send_burst(bus, rng, cfg, words, write_cfg=True):
    """写 CONFIG（可选）和 len(words) 个 TX_DATA，等全部帧完成。返回预计的总拍数。"""
    if write_cfg:
        await bus.write(R.CONFIG, cfg.word() | (rng.getrandbits(32) << 32), gap=rng.randint(0, 2))
    for w in words:
        await bus.write(R.TX_DATA, w | (rng.getrandbits(32) << 32), gap=rng.choice((0, 0, 1, 3)))
    cycles = len(words) * (R.frame_len(cfg) + 3) + 8
    return cycles


async def read_rx(bus, rng, what):
    s, e, v = await bus.read(rx_index(rng), what="RX_DATA")
    assert (v >> 32) == 1, f"{what}：RX_DATA 读到 {v:#x}，[32] valid 应为 1（帧已完成，RX FIFO 应有数据），[63:33] 应为 0"
    return v & 0xFFFFFFFF
