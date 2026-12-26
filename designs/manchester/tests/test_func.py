"""FUNC：顶层 manchester，回环打开，只经寄存器总线：每帧 1..1024 字节、DIV 16..65535 原样进入接收缓冲。

每帧之后读 RX_LEN（n 与 N 相同、r = 0）、逐字节读 RX_DATA，比较 CNT_INVALID 不增加、各计数器与模型相同、
STATUS 精确等于 0xF4（空闲、两缓冲空、回环）；TX_DIV_ACTIVE 等于本帧 D。另有在 TX FIFO 里预存几帧字节、逐帧 TX_START 的情况。
"""
import random

import cocotb

import mc_model as m
from mc_tb import R, drain_rx, rand_data, send_frame, top_setup, check_counters

TOP = "manchester"


@cocotb.test()
async def test_func(dut):
    rng = random.Random(random.getrandbits(64))
    tb, bus = await top_setup(dut)
    model = m.Top()

    cases = [(16, 1), (16, 2), (16, 1024), (17, 1), (17, 1024), (16, 3), (17, 5)]
    cases += [(16, n) for n in range(4, 12)]
    cases += [(18, 7), (19, 9), (20, 1), (20, 1024), (21, 13), (23, 2), (31, 6), (32, 4), (33, 33), (47, 8),
              (64, 100), (100, 1), (100, 17), (101, 3), (255, 2), (256, 1), (1000, 2), (4097, 1), (30001, 1),
              (65535, 1), (65534, 1)]
    cases += [(rng.randint(16, 40), rng.randint(1, 300)) for _ in range(6)]
    nf = 0
    for D, N in cases:
        data = rand_data(rng, N)
        before_inv = model.cnt["CNT_INVALID"]
        info = await send_frame(tb, bus, model, D, data, what=f"D={D} N={N}：")
        assert model.cnt["CNT_INVALID"] == before_inv and len(info["rx"]) == 1 and info["rx"][0]["bytes"] == data, \
            "测试内部错误：模型在无翻转回环里没有原样收到"
        await bus.read_expect(R["CNT_INVALID"], before_inv, what=f"D={D} N={N} 的帧之后 ")
        await bus.read_expect(R["RX_LEVEL"], N | (1 << 32), what=f"D={D} N={N} 的帧之后 ")
        await bus.read_expect(R["TX_DIV_ACTIVE"], D, what=f"D={D} N={N} 的帧之后 ")
        got = await drain_rx(bus, model, what=f"D={D} N={N}：")
        assert got == [(0, N, data)]
        await bus.read_expect(R["STATUS"], 0xF4, what=f"D={D} N={N} 读完之后 ")
        nf += 1
        if nf % 8 == 0:
            await check_counters(bus, model, what=f"第 {nf} 帧后 ")
            bus.check("FUNC：")

    # TX FIFO 里预存三帧（共 1024 字节），逐帧开始
    lens = [500, 23, 501]
    datas = [rand_data(rng, n) for n in lens]
    for d in datas:
        for b in d:
            await bus.write(R["TX_DATA"], b)
            model.write(R["TX_DATA"], b)
    await bus.read_expect(R["TX_LEVEL"], 1024, what="预存 1024 字节后 ")
    await bus.read_expect(R["STATUS"], model.status(), what="预存 1024 字节后 ")
    for i, (n, d) in enumerate(zip(lens, datas)):
        D = rng.choice([16, 17, 20])
        await send_frame(tb, bus, model, D, d, push=False, what=f"预存第 {i} 帧 D={D} N={n}：")
        await bus.read_expect(R["TX_LEVEL"], len(model.tx), what=f"预存第 {i} 帧发完后 ")
    got = await drain_rx(bus, model, what="预存三帧：")
    assert [g[2] for g in got] == datas
    await bus.read_expect(R["STATUS"], 0xF4, what="预存三帧读完之后 ")
    await check_counters(bus, model, what="FUNC 结束 ")
    assert model.cnt["CNT_INVALID"] == 0
    bus.check("FUNC：")
    dut._log.info(f"FUNC：{nf + 3} 帧原样收到")
