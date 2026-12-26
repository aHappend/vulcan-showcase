"""mul16s 功能与延迟测试（FUNC_EDGE、FUNC_RANDOM、FUNC_STREAM、LATENCY）。

只通过顶层端口驱动和读取；时钟周期 PERIOD_NS（mul16s_bench.py，交付周期 5 ns）。
参考模型：Python 整数乘法 a*b 的 32 位二进制补码；随机数由本文件写定的种子产生（固定）。
"""

import random

import cocotb

from mul16s_bench import (
    L_SPEC,
    MAX_WAIT,
    Bench,
    Checker,
)

TOP = "mul16s"
METRICS = {}

EDGES = (-32768, 32767, 0, 1, -1)
SEED_EDGE = 0x5EED_0001
SEED_RANDOM = 0x5EED_0002
SEED_STREAM = 0x5EED_0003
SEED_LATENCY = 0x5EED_0004
N_RANDOM = 100_000
N_EDGE_RANDOM = 1000


def rnd16(rng):
    return rng.randrange(-32768, 32768)


async def run_pairs(bench, pairs):
    """复位 5 拍，然后每拍连续送入 pairs，排空，检查每个都出来了。"""
    await bench.start()                    # 沿 #0：rst=1
    await bench.reset(4)                   # 沿 #1..#4：rst=1
    for a, b in pairs:
        await bench.cycle(0, 1, a, b)
    await bench.drain(MAX_WAIT + 2)
    await bench.finish_edge()
    bench.stop()
    chk = bench.chk
    chk.assert_drained("排空")
    assert chk.results == len(pairs), (
        f"[{chk.name}] 送入 {len(pairs)} 组，按 out_valid 收到正确结果 {chk.results} 组"
    )


@cocotb.test()
async def test_func_edge(dut):
    """边界值的 25 个有序对 + 每个边界值与 1000 个随机数在两种顺序下的组合（共 10,025 组）。"""
    rng = random.Random(SEED_EDGE)
    pairs = [(x, y) for x in EDGES for y in EDGES]
    assert len(pairs) == 25
    for x in EDGES:
        for _ in range(N_EDGE_RANDOM):
            r = rnd16(rng)
            pairs.append((x, r))
            pairs.append((r, x))
    assert len(pairs) == 25 + 2 * N_EDGE_RANDOM * len(EDGES)
    bench = Bench(dut, Checker(name="func_edge"))
    await run_pairs(bench, pairs)
    dut._log.info("func_edge: %d 组全部逐位正确，延迟 %s", len(pairs), sorted(set(bench.chk.latencies)))


@cocotb.test()
async def test_func_random(dut):
    """100,000 组全范围均匀随机有符号输入，每拍连续送入。"""
    rng = random.Random(SEED_RANDOM)
    pairs = [(rnd16(rng), rnd16(rng)) for _ in range(N_RANDOM)]
    bench = Bench(dut, Checker(name="func_random"))
    await run_pairs(bench, pairs)
    dut._log.info("func_random: %d 组全部逐位正确", len(pairs))


class LockingChecker(Checker):
    """第一个结果给出延迟 L，此后每个结果的延迟都必须等于 L，且到第 L 拍还没出来就失败。"""

    def edge(self, e, rst, valid, a, b, ov, p, t_ns):
        super().edge(e, rst, valid, a, b, ov, p, t_ns)
        if self.fixed_lat is None and self.latencies:
            self.fixed_lat = self.latencies[0]


def stim_value(rng):
    """随机操作数，偶尔取边界值。"""
    if rng.random() < 0.1:
        return rng.choice(EDGES)
    return rnd16(rng)


@cocotb.test()
async def test_func_stream(dut):
    """连续每拍输入、随机 in_valid 图样、复位时流水线中有数据：
    out_valid 图样 = 接收图样整体延后固定的 L，按序，乘积正确；rst=1 的沿后 out_valid=0；
    复位前的数据不再出现；rst=1 的沿上 in_valid=1 被丢弃；rst 第一次为 0 的沿上 in_valid=1 被接收。"""
    rng = random.Random(SEED_STREAM)
    chk = LockingChecker(name="func_stream")
    bench = Bench(dut, chk)

    async def valid(v):
        await bench.cycle(0, v, stim_value(rng), stim_value(rng))

    await bench.start()
    # 1) 复位 5 拍，每个复位沿上 in_valid=1（必须丢弃），rst 第一次为 0 的沿上 in_valid=1（必须接收）
    await bench.reset(4, valid_pattern=[1, 1, 1, 1], rng=rng)
    first_edge = bench.e + 1
    # 2) 连续 3000 拍每拍都有输入
    for _ in range(3000):
        await valid(1)
    # 3) 随机图样：不同密度
    for density, n in ((0.5, 3000), (0.1, 1500), (0.9, 3000), (0.25, 1500)):
        for _ in range(n):
            await valid(1 if rng.random() < density else 0)
    # 4) 规则图样：交替、两拍一组、孤立输入后隔 1..9 拍空闲
    for _ in range(200):
        await valid(1)
        await valid(0)
    for _ in range(100):
        await valid(1)
        await valid(1)
        await valid(0)
        await valid(0)
    for gap in range(1, 10):
        for _ in range(5):
            await valid(1)
            for _ in range(gap):
                await valid(0)
    results_before_resets = chk.results
    assert chk.fixed_lat is not None and chk.results > 0, (
        f"[func_stream] 送入 {chk.accepted} 组后一个结果也没有"
    )
    assert chk.first_accept_edge_out == first_edge, (
        f"[func_stream] 第一个结果属于沿 #{chk.first_accept_edge_out} 接收的输入，"
        f"应属于 rst 第一次为 0 的沿 #{first_edge}（该沿 in_valid=1，应被接收）"
    )
    # 5) 流水线中有数据时复位：复位前连续 n 个输入（n=1..L+2），复位宽 w=1..3 拍，
    #    复位沿上 in_valid 随机（含全 1），复位后第一沿 in_valid=1，再接 6 拍随机图样
    n_resets = 0
    for w in (1, 2, 3):
        for n in range(1, 8):
            for hole in (False, True):
                for i in range(n):
                    await valid(0 if (hole and i == n // 2 and n > 2) else 1)
                pat = [1] * w if (n % 2) else [rng.randrange(2) for _ in range(w)]
                for v in pat:
                    await bench.cycle(1, v, stim_value(rng), stim_value(rng))
                n_resets += 1
                await valid(1)            # rst 第一次为 0 的沿：必须接收
                for _ in range(6):
                    await valid(rng.randrange(2))
    # 6) 复位紧接在长连续流之后，且复位后立即再长连续流
    for _ in range(50):
        await valid(1)
    await bench.cycle(1, 1, stim_value(rng), stim_value(rng))
    n_resets += 1
    for _ in range(50):
        await valid(1)
    # 排空
    await bench.drain(MAX_WAIT + 2)
    await bench.finish_edge()
    bench.stop()
    chk.assert_drained("排空")
    assert chk.dropped > 0, (
        f"[func_stream] {n_resets} 次复位都没有作废任何在途输入：测试没有在流水线有数据时复位"
    )
    assert len(set(chk.latencies)) == 1, f"[func_stream] 延迟不固定：{sorted(set(chk.latencies))}"
    assert chk.results == chk.accepted - chk.dropped, (
        f"[func_stream] 接收 {chk.accepted}，复位作废 {chk.dropped}，按 out_valid 收到 {chk.results}"
    )
    dut._log.info(
        "func_stream: 接收 %d，结果 %d（复位前 %d），复位 %d 次作废在途 %d，固定延迟 %d",
        chk.accepted, chk.results, results_before_resets, n_resets, chk.dropped, chk.fixed_lat,
    )


@cocotb.test()
async def test_latency(dut):
    """从端口测出 L：30 个孤立输入（各隔 12 拍空闲）和一段 64 拍的连续输入，每个结果的延迟都相同，
    记 METRICS["latency_cycles"]；要求 1 <= L <= 4 且 L 等于 spec 写定的 L_SPEC（= 3）。"""
    rng = random.Random(SEED_LATENCY)
    chk = Checker(name="latency")
    bench = Bench(dut, chk)
    await bench.start()
    await bench.reset(4)
    n_in = 0
    for _ in range(30):
        await bench.cycle(0, 1, stim_value(rng), stim_value(rng))
        n_in += 1
        for _ in range(12):
            await bench.cycle(0, 0, stim_value(rng), stim_value(rng))
    for _ in range(64):
        await bench.cycle(0, 1, stim_value(rng), stim_value(rng))
        n_in += 1
    await bench.drain(MAX_WAIT + 2)
    await bench.finish_edge()
    bench.stop()
    chk.assert_drained("排空")
    assert chk.results == n_in, f"[latency] 送入 {n_in} 组，收到 {chk.results} 组"
    lats = sorted(set(chk.latencies))
    assert len(lats) == 1, f"[latency] 延迟不固定：测到 {lats}（孤立输入与连续输入）"
    lat = lats[0]
    METRICS["latency_cycles"] = lat
    dut._log.info("latency: L = %d 拍（%d 个结果全部相同）", lat, chk.results)
    assert 1 <= lat <= 4, f"[latency] L = {lat} 拍，合同要求 1..4 拍"
    assert lat == L_SPEC, f"[latency] L = {lat} 拍，spec/architecture.md §3 写定 L = {L_SPEC}"
