"""BUF：顶层 manchester 的发送、接收缓冲边界（spec §7.1、§7.2、§7.2a）。

- 读空：RX_DATA、RX_LEN 读 0，CNT_RXD_UNDER / CNT_RXL_UNDER +1，STATUS 的粘滞位置位，CLEAR bit0 清。
- TX 写满再写：1024 字节后再写 3 次被忽略（CNT_TX_OVF、TX_OVF、TX_LEVEL 仍 1024、TX_FULL），发出的 1024 字节就是先写的。
  CLEAR bit1 在空闲时清 TX FIFO，在发送中无效。
- RX 数据放不下：1000+24 刚好放满；再来 1 字节的帧整帧丢弃；读出 10 字节后来 1024 字节的帧（只放得下 10）整帧丢弃；
  再来 10 字节刚好放满；接收中写 CLEAR bit2 无效；已存数据逐字节不变。
- 记录满：1024 个 1 字节帧（只读数据不读记录）后第 1025 帧被丢弃；1024 条记录逐条读出不变。
按 §7.2a，写满 TX 时不在发送中写，测 RX 放不下时接收中不读 RX_DATA。
"""
import random

import cocotb

import mc_model as m
from mc_tb import R, check_counters, rand_data, send_frame, top_setup, wait_idle

TOP = "manchester"


async def expect_status(bus, model, what):
    await bus.read_expect(R["STATUS"], model.status(), what=what)
    await bus.read_expect(R["TX_LEVEL"], len(model.tx), what=what)
    await bus.read_expect(R["RX_LEVEL"], model.read(R["RX_LEVEL"]), what=what)


async def pop_records(bus, model, k, what):
    for i in range(k):
        want = model.read(R["RX_LEN"])
        await bus.read_expect(R["RX_LEN"], want, what=f"{what}第 {i} 条记录 ")


async def pop_data(bus, model, k, what):
    for i in range(k):
        want = model.read(R["RX_DATA"])
        await bus.read_expect(R["RX_DATA"], want, what=f"{what}第 {i} 个字节 ")


@cocotb.test()
async def test_buf(dut):
    rng = random.Random(random.getrandbits(64))
    tb, bus = await top_setup(dut)
    model = m.Top()

    async def w(name, v):
        await bus.write(R[name], v)
        return model.write(R[name], v)

    # ---- 读空
    for name in ("RX_DATA", "RX_LEN", "RX_DATA"):
        want = model.read(R[name])
        await bus.read_expect(R[name], want, what="复位后读空的 ")
    await expect_status(bus, model, "读空之后 ")
    await check_counters(bus, model, "读空之后 ")
    await w("CLEAR", 1)
    await expect_status(bus, model, "CLEAR bit0 之后 ")

    # ---- TX 写满再写
    await w("CTRL", 1)
    await w("DIV", 16)
    big = [rng.randrange(256) for _ in range(1024)]
    for b in big:
        await w("TX_DATA", b)
    await expect_status(bus, model, "TX FIFO 写入 1024 字节后 ")
    for b in (0xEE, 0x11, 0x77):
        await w("TX_DATA", b)
    await expect_status(bus, model, "TX FIFO 满后再写 3 次 ")
    await bus.read_expect(R["CNT_TX_OVF"], 3, what="TX FIFO 满后再写 3 次 ")
    info = await send_frame(tb, bus, model, 16, big, push=False, what="发出满的 TX FIFO：")
    assert info["rx"][0]["bytes"] == big
    await bus.read_expect(R["RX_LEN"], model.read(R["RX_LEN"]), what="满 TX FIFO 发出的帧 ")
    await pop_data(bus, model, 1024, "满 TX FIFO 发出的帧（应是先写的 1024 字节）")
    await expect_status(bus, model, "满 TX FIFO 的帧读完后 ")

    # ---- CLEAR bit1：空闲时清空 TX，发送中无效
    for b in rand_data(rng, 10):
        await w("TX_DATA", b)
    await w("CLEAR", 2)
    await expect_status(bus, model, "空闲时 CLEAR bit1 后 ")
    d20 = rand_data(rng, 20)
    for b in d20:
        await w("TX_DATA", b)
    await w("TX_START", 10)
    await tb.skip(30)
    await w("CLEAR", 2)          # 发送中：无效
    await wait_idle(tb, bus, 16, 10, "CLEAR bit1 在发送中：")
    model.run_frame()
    await expect_status(bus, model, "发送中写 CLEAR bit1 之后（应无效，TX 仍有 10 字节）")
    await send_frame(tb, bus, model, 16, d20[10:], push=False, what="CLEAR bit1 无效后余下 10 字节：")
    await pop_records(bus, model, 2, "两帧 10 字节 ")
    await pop_data(bus, model, 20, "两帧 10 字节 ")
    await expect_status(bus, model, "两帧 10 字节读完后 ")

    # ---- RX 数据放不下
    fa = rand_data(rng, 1000)
    fb = rand_data(rng, 24)
    await send_frame(tb, bus, model, 16, fa, what="RX 帧 A（1000）：")
    await send_frame(tb, bus, model, 17, fb, what="RX 帧 B（24，刚好放满 1024）：")
    await expect_status(bus, model, "RX 放满 1024 字节后 ")
    assert model.read(R["RX_LEVEL"]) == 1024 | (2 << 32)
    info = await send_frame(tb, bus, model, 16, [0x5A], what="RX 满时来 1 字节的帧 C：")
    assert info["rx"][0]["dropped"]
    await expect_status(bus, model, "帧 C 被丢弃后 ")
    await check_counters(bus, model, "帧 C 被丢弃后 ")
    await pop_data(bus, model, 10, "腾出 10 字节：")
    info = await send_frame(tb, bus, model, 16, rand_data(rng, 1024), what="只剩 10 字节空间时来 1024 字节的帧 D：")
    assert info["rx"][0]["dropped"]
    await expect_status(bus, model, "帧 D 被整帧丢弃后 ")
    fe = rand_data(rng, 10)
    info = await send_frame(tb, bus, model, 20, fe, what="帧 E（10，刚好放满）：")
    assert not info["rx"][0]["dropped"]
    await expect_status(bus, model, "帧 E 之后 ")
    # 接收中写 CLEAR bit2：无效（RX_BUSY=1）
    ff = rand_data(rng, 100)
    for a, v in ((R["CLEAR"], 1), (R["DIV"], 16)):
        await bus.write(a, v)
        model.write(a, v)
    for b in ff:
        await w("TX_DATA", b)
    await w("TX_START", 100)
    await tb.skip(6000)
    await w("CLEAR", 4)
    await wait_idle(tb, bus, 16, 100, "CLEAR bit2 在接收中：")
    info = model.run_frame()
    assert info["rx"][0]["dropped"]
    await expect_status(bus, model, "接收中写 CLEAR bit2 之后（应无效）")
    await check_counters(bus, model, "RX 放不下的几帧之后 ")
    await pop_records(bus, model, 3, "A、B、E 三条记录 ")
    await pop_data(bus, model, 1024, "A 余下 990、B 24、E 10 字节 ")
    for name in ("RX_LEN", "RX_DATA"):
        await bus.read_expect(R[name], model.read(R[name]), what="全部读完后读空的 ")
    await expect_status(bus, model, "RX 读空之后 ")
    # 空闲时 CLEAR bit2 清空 RX
    await send_frame(tb, bus, model, 16, rand_data(rng, 7), what="CLEAR bit2 前的帧：")
    await w("CLEAR", 4)
    await expect_status(bus, model, "空闲时 CLEAR bit2 后 ")
    await w("CLEAR", 1)

    # ---- 记录满 1024 条
    ones = [rng.randrange(256) for _ in range(1024)]
    for b in ones:
        await w("TX_DATA", b)
    for i in range(1024):
        await w("TX_START", 1)
        await wait_idle(tb, bus, 16, 1, f"记录满测试第 {i} 帧：")
        model.run_frame()
        await bus.read_expect(R["RX_DATA"], model.read(R["RX_DATA"]), what=f"记录满测试第 {i} 帧 ")
    await expect_status(bus, model, "1024 条记录后 ")
    assert model.read(R["RX_LEVEL"]) == 1024 << 32
    info = await send_frame(tb, bus, model, 16, [0xA5], what="记录满时的第 1025 帧：")
    assert info["rx"][0]["dropped"]
    await expect_status(bus, model, "第 1025 帧被丢弃后 ")
    await check_counters(bus, model, "记录满之后 ")
    await pop_records(bus, model, 1024, "1024 条记录 ")
    await bus.read_expect(R["RX_LEN"], model.read(R["RX_LEN"]), what="1024 条记录读完后读空的 ")
    await bus.read_expect(R["RX_DATA"], model.read(R["RX_DATA"]), what="记录满测试末尾读空的 ")
    d = rand_data(rng, 5)
    await send_frame(tb, bus, model, 17, d, what="记录腾空后再收一帧：")
    await pop_records(bus, model, 1, "记录腾空后 ")
    await pop_data(bus, model, 5, "记录腾空后 ")
    await expect_status(bus, model, "BUF 结束 ")
    await check_counters(bus, model, "BUF 结束 ")
    bus.check("BUF：")
