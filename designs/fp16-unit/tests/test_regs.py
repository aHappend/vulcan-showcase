"""REGS：寄存器接口按 spec/architecture.md §2–§4 工作。每一拍的应答都由逐沿模型（fp16_bus.RegModel）检查：
读后恰好一拍 rvalid=1、rdata 是沿前的值，其余拍 rvalid=0。场景：复位中的访问、复位值、读回、未定义地址和别名、
只读寄存器的写、未定义操作码（DONE=0 和 DONE=1 两种情形）、按拍的 BUSY/DONE/RESULT/OPCOUNT、忙时写 CONTROL、
运算中写 OPERANDS（含与完成同沿）、读写同沿、标志只反映最近一次、5 拍间隔背靠背运算、运算中复位、随机流量。"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

from fp16_ref import ADD, SUB, MUL, NX, UF, OF, NV, ID_VALUE, ref_fast, result_word, flag_str, EDGE_VALUES
from fp16_bus import (Cycles, REG_ID, REG_OPERANDS, REG_CONTROL, REG_RESULT, REG_STATUS, REG_OPCOUNT)

TOP = "fp16_unit"
METRICS = {}

UNDEF_OPS = (0, 4, 5, 6, 7)


async def start_op(c, op, a, b, why=""):
    """写 OPERANDS，再写 CONTROL（采样它的沿是 t）；返回时下一次 step 就在沿 t+1 被采样。"""
    await c.wr(REG_OPERANDS, (b << 16) | a, why)
    await c.wr(REG_CONTROL, op, why)


@cocotb.test()
async def test_regs(dut):
    rng = random.Random(0x647EC2A0)
    Clock(dut.clk, 10, unit="ns").start()
    dut.rst_n.value = 1
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    await FallingEdge(dut.clk)
    await Timer(2, unit="ns")
    # 复位前：设计状态未知，不检查；随便做一次写和运算，让复位有东西可清
    dut.reg_write.value = 1
    dut.reg_addr.value = REG_OPERANDS
    dut.reg_wdata.value = 0x7BFF_7BFF
    await Timer(10, unit="ns")
    dut.reg_addr.value = REG_CONTROL
    dut.reg_wdata.value = ADD
    await Timer(10, unit="ns")
    dut.reg_write.value = 0
    await Timer(20, unit="ns")

    c = Cycles(dut)
    # ---- 复位 6 拍，复位中的读写不应答、不生效
    await c.step(rst=True, why="复位")
    await c.step(REG_ID, read=True, rst=True, why="复位中的读不应答")
    await c.step(REG_OPERANDS, write=0x1234_5678, rst=True, why="复位中的写被忽略")
    await c.step(REG_CONTROL, write=MUL, rst=True, why="复位中的写被忽略")
    await c.step(REG_STATUS, read=True, rst=True, why="复位中的读不应答")
    await c.step(REG_OPERANDS, write=0xFFFF_FFFF, rst=True, why="复位最后一拍的写被忽略")

    # ---- 复位值（spec §4 末尾）：ID 常数，其余 0；连续每拍一读
    for a in (REG_ID, REG_OPERANDS, REG_CONTROL, REG_RESULT, REG_STATUS, REG_OPCOUNT, REG_ID):
        await c.rd(a, "复位值")
    got = await c.rd(REG_ID, "ID 常数")
    assert got == ID_VALUE
    await c.idle(2, "复位后空闲：rvalid 应为 0")

    # ---- 未定义地址读 0（照样应答），地址全 18 位译码：r | 1<<k 不是 r 的别名
    undef = [6, 7, 8, 15, 16, 0x100, 0x1FF00, 0x20000, 0x3FFFF, 0x3FFFA]
    for r in range(6):
        for k in range(3, 18):
            undef.append(r | (1 << k))
    for a in undef:
        await c.rd(a, "未定义地址读 0")

    # ---- OPERANDS 读回：[63:32] 读 0
    for v in (0xFFFF_FFFF_FFFF_FFFF, 0xA5A5_5A5A_3C00_C000, 0x0000_0000_8001_7E00, 0x1234_5678_9ABC_DEF0):
        await c.wr(REG_OPERANDS, v, "OPERANDS 写")
        await c.rd(REG_OPERANDS, "OPERANDS 读回，[63:32] 读 0")
    # 读写同沿：读返回沿前的值
    await c.step(REG_OPERANDS, read=True, write=0x0BAD_F00D, why="同沿读写 OPERANDS：读返回旧值")
    await c.rd(REG_OPERANDS, "同沿写之后读到新值")

    # ---- 写只读寄存器和未定义地址：被忽略
    for a in (REG_ID, REG_RESULT, REG_STATUS, REG_OPCOUNT, 6, 0x3FFFF):
        await c.wr(a, 0xFFFF_FFFF_FFFF_FFFF, "写只读寄存器/未定义地址被忽略")
    for a in (REG_ID, REG_OPERANDS, REG_CONTROL, REG_RESULT, REG_STATUS, REG_OPCOUNT):
        await c.rd(a, "写只读寄存器后不变")
    # CONTROL 和 OPERANDS 的别名地址写：不生效，CONTROL 别名不启动
    for k in range(3, 18):
        await c.wr(REG_CONTROL | (1 << k), MUL, f"CONTROL 的别名 {REG_CONTROL | (1 << k):#x} 写被忽略，不启动")
        await c.rd(REG_STATUS, "别名写后 STATUS 仍为 0")
        await c.wr(REG_OPERANDS | (1 << k), 0x5555_AAAA, "OPERANDS 的别名写被忽略")
        await c.rd(REG_OPERANDS, "别名写后 OPERANDS 不变")
    await c.rd(REG_OPCOUNT, "别名写没有启动运算")

    # ---- 未定义操作码，DONE=0（复位后尚无运算）：ERR=1，CONTROL 读回该值，其他不变
    await c.wr(REG_OPERANDS, (0x4000 << 16) | 0x3C00)
    for op in UNDEF_OPS:
        await c.wr(REG_CONTROL, op | 0xFFFF_FFFF_FFFF_FFF8 if op else 0xF0, f"未定义操作码 {op}（高位带杂散）")
        await c.rd(REG_STATUS, "拒绝后 STATUS = ERR（0x4）")
        await c.rd(REG_CONTROL, "CONTROL 读回被拒绝的操作码")
        await c.rd(REG_RESULT, "拒绝后 RESULT 不变（仍为 0）")
        await c.rd(REG_OPCOUNT, "拒绝后 OPCOUNT 不变")
        await c.idle(5, "拒绝后不应开始运算")
        await c.rd(REG_STATUS, "5 拍后仍只有 ERR，没有完成")
    assert c.m.rejected == 5 and c.m.accepted == 0

    # ---- 接受启动：每拍读 STATUS，t+1..t+4 为 0x1，t+5 起 0x2；合法启动清 ERR
    await start_op(c, ADD, 0x3C00, 0x4000, "ERR=1 后的合法启动")
    sts = [await c.rd(REG_STATUS, f"沿 t+{k} 的 STATUS") for k in range(1, 9)]
    assert sts == [1, 1, 1, 1, 2, 2, 2, 2], f"STATUS 逐拍 {sts}"
    # 每拍读 RESULT：t+1..t+4 旧值，t+5 起新值
    old = c.m.result
    await start_op(c, MUL, 0x7BFF, 0x4000, "逐拍读 RESULT")
    res = [await c.rd(REG_RESULT, f"沿 t+{k} 的 RESULT") for k in range(1, 8)]
    new = result_word(MUL, 0x7BFF, 0x4000, 0x7C00, OF | NX)
    assert res == [old] * 4 + [new] * 3
    # 每拍读 OPCOUNT 和 CONTROL：沿 t 上就更新
    await start_op(c, SUB, 0x3C01, 0x3C00, "OPCOUNT 和 CONTROL 在沿 t 更新")
    await c.rd(REG_OPCOUNT, "沿 t+1 的 OPCOUNT 已加 1")
    await c.rd(REG_CONTROL, "沿 t+1 的 CONTROL 读回 SUB")
    await c.rd(REG_OPERANDS, "运算中读 OPERANDS")
    await c.rd(REG_STATUS, "沿 t+4 仍忙")
    await c.rd(REG_STATUS, "沿 t+5 完成")
    await c.rd(REG_RESULT, "SUB 1.0009765625-1 = 2^-10")
    assert c.m.result & 0xFFFFF == 0x1400

    # ---- 未定义操作码，DONE=1：STATUS = DONE|ERR = 0x6，RESULT/OPCOUNT 不变；换操作数再拒绝，RESULT 仍不变
    for op in UNDEF_OPS:
        await c.wr(REG_OPERANDS, rng.getrandbits(32), "拒绝前换操作数")
        await c.wr(REG_CONTROL, op, f"DONE=1 时的未定义操作码 {op}")
        await c.rd(REG_STATUS, "拒绝后 STATUS = DONE|ERR（0x6）")
        await c.rd(REG_RESULT, "拒绝后 RESULT 不变")
        await c.rd(REG_CONTROL, "CONTROL 读回被拒绝的操作码")
        await c.wr(REG_CONTROL, rng.choice(UNDEF_OPS), "连续两次拒绝，ERR 仍为 1")
        await c.rd(REG_STATUS, "仍为 0x6")
        await c.rd(REG_OPCOUNT, "OPCOUNT 不变")
    await start_op(c, MUL, 0x3C00, 0x3C00, "拒绝后合法启动清 ERR")
    await c.rd(REG_STATUS, "沿 t+1：ERR 已清，BUSY")
    await c.idle(3)
    await c.rd(REG_STATUS, "沿 t+5：0x2")

    # ---- 忙时写 CONTROL 被忽略（t+1..t+4 每拍一次，含未定义操作码），沿 t+5 的启动被接受
    await start_op(c, MUL, 0x3DA8, 0x02D4, "忙时写")
    await c.wr(REG_CONTROL, ADD, "沿 t+1 忙，忽略")
    await c.wr(REG_CONTROL, SUB, "沿 t+2 忙，忽略")
    await c.wr(REG_CONTROL, 5, "沿 t+3 忙时的未定义操作码：忽略，不置 ERR")
    await c.wr(REG_CONTROL, ADD, "沿 t+4（完成沿）沿前忙，忽略")
    await c.rd(REG_STATUS, "沿 t+5：0x2，无 ERR")
    await c.rd(REG_CONTROL, "CONTROL 仍为 MUL")
    await c.rd(REG_RESULT, "RESULT 是 MUL 0x3DA8×0x02D4 = 0x0400 NX")
    await c.rd(REG_OPCOUNT, "OPCOUNT 只加了 1")
    assert c.m.ignored_busy == 4
    # 最短间隔 5 拍：t+4 的写被忽略，t+5 的写被接受
    await start_op(c, ADD, 0x7BFF, 0x7BFF, "最短间隔")
    await c.idle(3)
    await c.wr(REG_CONTROL, SUB, "沿 t+4 忽略")
    await c.wr(REG_CONTROL, MUL, "沿 t+5 接受（操作数仍是 0x7BFF,0x7BFF）")
    await c.rd(REG_STATUS, "第二次的 t+1：忙")
    await c.rd(REG_RESULT, "第一次的结果 0x7C00 OF|NX")
    await c.idle(2)
    await c.rd(REG_STATUS, "第二次的 t+5：完成")
    await c.rd(REG_RESULT, "第二次的结果 MUL 0x7BFF×0x7BFF")

    # ---- 运算中写 OPERANDS（t+1 和完成沿 t+4）不影响本次结果；RESULT 回显锁存的旧 A、B
    await start_op(c, ADD, 0x03FF, 0x0001, "运算中写 OPERANDS")
    await c.wr(REG_OPERANDS, (0x3C00 << 16) | 0x7BFF, "沿 t+1 写 OPERANDS")
    await c.idle(1)
    await c.rd(REG_OPERANDS, "沿 t+3 读 OPERANDS：新值")
    await c.wr(REG_OPERANDS, (0xC000 << 16) | 0x0001, "沿 t+4 与完成同沿写 OPERANDS")
    await c.rd(REG_RESULT, "RESULT = 0x03FF+0x0001 = 0x0400，回显旧操作数")
    await c.rd(REG_OPERANDS, "OPERANDS 是 t+4 写的新值")
    assert c.m.result == result_word(ADD, 0x03FF, 0x0001, 0x0400, 0)
    # 同沿读写 CONTROL：读返回旧 CONTROL，写照样启动
    await c.step(REG_CONTROL, read=True, write=SUB, why="同沿读写 CONTROL：读旧值，启动 SUB")
    await c.idle(3)
    await c.rd(REG_STATUS, "沿 t+4 仍忙")
    await c.rd(REG_STATUS, "沿 t+5 完成")
    await c.rd(REG_RESULT, "SUB 用 t+4 写入的操作数 0x0001 − 0xC000")
    # 同沿读写 STATUS（只读）：写被忽略
    await c.step(REG_STATUS, read=True, write=0x7, why="同沿读写 STATUS：读 0x2，写被忽略")
    await c.rd(REG_STATUS)

    # ---- 标志只反映最近一次运算
    seq = [(MUL, 0x7BFF, 0x4000, OF | NX), (ADD, 0x3C00, 0x3C00, 0), (SUB, 0x7C00, 0x7C00, NV),
           (MUL, 0x3C00, 0x3C00, 0), (MUL, 0x0001, 0x3800, UF | NX), (ADD, 0x0001, 0x0001, 0),
           (MUL, 0x3BFF, 0x0400, UF | NX), (MUL, 0x3DA8, 0x02D4, NX), (MUL, 0x7E00, 0x3C00, 0),
           (ADD, 0x7C01, 0x0000, NV), (MUL, 0xFE01, 0x3C00, 0), (ADD, 0x7BFF, 0x7BFF, OF | NX),
           (SUB, 0x3C00, 0x3C00, 0)]
    for op, a, b, f in seq:
        await start_op(c, op, a, b, "标志不累积")
        await c.idle(4)
        got = await c.rd(REG_RESULT, f"标志应只有 {flag_str(f)}")
        assert (got >> 16) & 0xF == f, f"{op} {a:#x},{b:#x}：标志 {flag_str((got >> 16) & 0xF)}，应为 {flag_str(f)}"

    # ---- 背靠背：间隔 5 拍（最短）的 300 次运算，t+1 写下一次的 OPERANDS，t+2 读上一次的 RESULT，
    #      t+3 读 STATUS（忙），t+4 读 OPCOUNT；再做间隔 5–8 拍随机的 300 次
    pool = EDGE_VALUES + [rng.getrandbits(16) for _ in range(30)]

    def rnd_pair():
        if rng.random() < 0.15 and c.m.lat is not None:
            return c.m.lat[1], c.m.lat[2]          # 与上一次相同的操作数
        return rng.choice(pool), rng.choice(pool)
    a, b = rnd_pair()
    await c.wr(REG_OPERANDS, (b << 16) | a)
    for k in range(300):
        await c.wr(REG_CONTROL, rng.choice((ADD, SUB, MUL)), "背靠背 5 拍间隔：沿 t 启动")
        a, b = rnd_pair()
        await c.wr(REG_OPERANDS, (b << 16) | a, "沿 t+1 写下一次的操作数")
        await c.rd(REG_RESULT, "沿 t+2 读上一次的结果")
        await c.rd(REG_STATUS, "沿 t+3 忙")
        await c.rd(REG_OPCOUNT, "沿 t+4")
    for k in range(300):
        await c.wr(REG_CONTROL, rng.choice((ADD, SUB, MUL)), "背靠背随机间隔")
        a, b = rnd_pair()
        await c.wr(REG_OPERANDS, (b << 16) | a)
        await c.rd(REG_RESULT)
        gap = rng.randint(5, 8)
        for _ in range(gap - 3):
            await c.rd(rng.choice((REG_STATUS, REG_RESULT, REG_CONTROL)))
    await c.idle(4)
    await c.rd(REG_RESULT, "最后一次的结果")

    # ---- 运算中复位：所有寄存器回到复位值，之后没有迟到的完成
    await start_op(c, MUL, 0x7BFF, 0x7BFF, "运算中复位")
    await c.rd(REG_STATUS, "t+1 忙")
    await c.step(REG_STATUS, read=True, rst=True, why="t+2 复位，读不应答")
    await c.step(rst=True)
    for a in (REG_ID, REG_OPERANDS, REG_CONTROL, REG_RESULT, REG_STATUS, REG_OPCOUNT):
        await c.rd(a, "运算中复位后的复位值")
    for _ in range(8):
        await c.rd(REG_STATUS, "复位后没有迟到的完成")
    await c.rd(REG_RESULT, "复位后 RESULT 仍为 0")
    await start_op(c, ADD, 0x3C00, 0x3C00, "复位后正常运算")
    await c.idle(4)
    await c.rd(REG_RESULT, "复位后 1+1 = 2")
    await c.rd(REG_OPCOUNT, "复位后 OPCOUNT = 1")

    # ---- 随机流量 30,000 拍：每拍按模型检查
    for _ in range(30000):
        x = rng.randrange(100)
        if x < 25:
            await c.idle(1, "随机流量")
        elif x < 58:
            await c.rd(rng.choice((0, 1, 2, 3, 4, 4, 4, 3, 3, 5, 6, rng.getrandbits(18))), "随机流量读")
        elif x < 72:
            v = rng.getrandbits(64) if rng.random() < 0.3 else (
                (rng.choice(pool) << 16) | rng.choice(pool) | (rng.getrandbits(32) << 32))
            await c.wr(REG_OPERANDS, v, "随机流量写 OPERANDS")
        elif x < 90:
            opc = rng.choice((ADD, SUB, MUL, ADD, SUB, MUL, 0, 4, 5, 6, 7))
            await c.wr(REG_CONTROL, opc | (rng.getrandbits(61) << 3 if rng.random() < 0.3 else 0),
                       "随机流量写 CONTROL")
        elif x < 95:
            a = rng.choice((0, 1, 2, 3, 4, 5))
            await c.step(a, read=True, write=rng.getrandbits(64) if a != 2 else rng.randrange(8),
                         why="随机流量同沿读写")
        else:
            await c.wr(rng.choice((0, 3, 4, 5, 6, 7, rng.getrandbits(18))), rng.getrandbits(64),
                       "随机流量写只读/未定义地址")
    await c.idle(5)
    for a in (REG_OPCOUNT, REG_STATUS, REG_RESULT, REG_CONTROL, REG_OPERANDS):
        await c.rd(a, "结束")
    m = c.m
    dut._log.info(f"REGS：{c.cycle} 拍逐拍检查，{c.reads} 次读比对；接受启动 {m.accepted}，拒绝未定义操作码 {m.rejected}，"
                  f"忙时 CONTROL 写忽略 {m.ignored_busy}，完成 {m.completed}")
    METRICS["cycles_checked"] = c.cycle
