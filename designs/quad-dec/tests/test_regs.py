"""REGS：寄存器表（spec 第 6 节）——复位值、读写位、只读/只写、副作用、总线协议、18 位全译码。"""

import random

import cocotb

import qd_model as qm
from qd_bench import new_bench
from qd_model import name

RO = [qm.ID, qm.STATUS, qm.DIR, qm.VEL_CNT, qm.VEL_LAST, qm.GEN_STEP] + list(range(qm.VEL_BUF0, qm.VEL_BUF0 + 16))


async def check_reset_values(b, what):
    for a in qm.DEFINED:
        v = await b.read(a, what=what)
        assert v == qm.RESET_VALUES[a], \
            f"edge {b.edge}: {name(a)} after reset = {v:#x}, want the spec 6 reset value {qm.RESET_VALUES[a]:#x} {what}"


async def busy_state(b, rng):
    """让设计进入一个非复位的状态：位置、计数、发生器运行中、测速缓冲非 0。"""
    await b.config(ctrl=qm.ctrl_word(0, 1, 2), manual=5, vel_win=7, steps=40, per=3,
                   cfg=qm.cfg_word(0, 3, 2), phase=1,
                   glitches=[qm.glitch_word(5, 1, 2, 1)], illegals=[qm.illegal_word(9, 1)],
                   init=qm.init_word(0x12345678, 0), start=True)
    await b.idle(60)
    await b.write(qm.ERR_CNT, 0)


@cocotb.test()
async def test_regs__reset_and_rw(dut):
    """复位值；可写寄存器的读回位（全 1、全 0、随机）；只读寄存器写无效果；只写寄存器读 0；复位清掉一切。"""
    rng = random.Random(0x5245_4753)
    b = await new_bench(dut, check_idle_rdata=True)
    await check_reset_values(b, "(first reset)")
    # 可写寄存器：全 1、随机、全 0，读回定义的位（与模型无关地检查掩码）
    for a, mask in qm.RW_MASK.items():
        for val in (qm.M64, rng.getrandbits(64), rng.getrandbits(64), 0):
            await b.write(a, val)
            got = await b.read(a)
            assert got == val & mask, \
                f"edge {b.edge}: {name(a)} wrote {val:#018x}, read {got:#018x}, want {val & mask:#018x} (defined bits {mask:#x})"
    # POS：写入任意 32 位，读回符号扩展
    for val in (0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0xDEADBEEF_00000001, rng.getrandbits(64)):
        await b.write(qm.POS, val)
        got = await b.read(qm.POS)
        assert got == qm.sext32(val), f"edge {b.edge}: POS wrote {val:#x}, read {got:#x}, want {qm.sext32(val):#x}"
    # 只读寄存器：写无效果（模型对照：值不变）
    for a in RO:
        await b.write(a, rng.getrandbits(64) | 1)
        await b.read(a)
    # 只写寄存器读 0
    for a in (qm.INIT, qm.GEN_CTRL):
        got = await b.read(a)
        assert got == 0, f"edge {b.edge}: {name(a)} read {got:#x}, want 0 (write-only)"
    # INIT：预置位置和方向（wdata[32]），清两个计数
    await b.write(qm.INIT, qm.init_word(0xCAFEF00D, 0))
    assert await b.read(qm.POS) == qm.sext32(0xCAFEF00D)
    d = await b.read(qm.DIR)
    assert d == 0, f"edge {b.edge}: DIR after INIT with wdata[32]=0 is {d}, want 0"
    await b.write(qm.INIT, qm.init_word(5, 1))
    d = await b.read(qm.DIR)
    assert d == 1, f"edge {b.edge}: DIR after INIT with wdata[32]=1 is {d}, want 1"
    # 进入非复位状态，再复位：所有寄存器回到复位值（包括只写某些寄存器时用到的派生状态）
    for rnd in range(3):
        await busy_state(b, rng)
        await b.read_all(what="(before reset)")
        await b.reset(cycles=2 + rnd)
        await check_reset_values(b, f"(reset #{rnd + 2} while the generator ran)")
        # 复位后只写一部分：启动一个只设了步数的运行，其他配置必须是复位值
        await b.write(qm.GEN_STEPS, 3)
        await b.write(qm.GEN_CTRL, 1)
        await b.wait_done()
        p = await b.read(qm.POS)
        assert p == 3, f"edge {b.edge}: after reset, 3 steps with PER/GDIR/FILT at reset values: POS={p:#x}, want 3"
        await b.read_all()


@cocotb.test()
async def test_regs__protocol(dut):
    """读应答恰好在下一拍、恰好一拍；不应答的拍 rdata=0；背靠背读；同拍又读又写读到旧值；读没有副作用。"""
    rng = random.Random(0x50524F54)
    b = await new_bench(dut, check_idle_rdata=True)
    await b.config(ctrl=qm.ctrl_word(1, 0, 0), init=qm.init_word(100, 1))
    # 背靠背读，每拍一个，混合写
    for i in range(3000):
        r = rng.random()
        if r < 0.55:
            await b.read(rng.choice(qm.DEFINED + [rng.randrange(1 << 18)]))
        elif r < 0.7:
            await b.write(qm.MANUAL, rng.randint(0, 7))
        elif r < 0.8:
            a = rng.choice(list(qm.RW_MASK) + [qm.POS])
            if a in (qm.CTRL,):
                v = qm.ctrl_word(1, rng.randint(0, 1), rng.choice([0, 0, 1, 2]))
            else:
                v = rng.getrandbits(64)
            await b.write(a, v)
        elif r < 0.9:
            # 同拍又读又写：读到写之前的值
            a = rng.choice(list(qm.RW_MASK) + [qm.POS, qm.ERR_CNT, qm.IDX_CNT])
            if a == qm.CTRL:
                v = qm.ctrl_word(1, rng.randint(0, 1), rng.choice([0, 1]))
            else:
                v = rng.getrandbits(64)
            before = b.m.read_reg(a)
            got = await b.rw(a, v)
            assert got == before, f"edge {b.edge}: read+write of {name(a)} in one cycle read {got:#x}, want the old value {before:#x}"
        else:
            await b.idle(rng.randint(1, 4))
    # 读没有副作用：同一寄存器连读 2 次相同（模型也这么说），ERR_CNT/IDX_CNT 读不清零
    await b.write(qm.MANUAL, 0)
    await b.idle(5)
    await b.write(qm.MANUAL, 3)          # 非法跳变一次（00 -> 11）
    await b.idle(6)
    for _ in range(3):
        e = await b.read(qm.ERR_CNT)
    assert e >= 1, f"edge {b.edge}: ERR_CNT={e} after an illegal 00->11 change, want >= 1 and unchanged by reads"
    # 只写/计数清零：写任意值清 0
    await b.write(qm.ERR_CNT, 0xFFFF_FFFF_FFFF_FFFF)
    e = await b.read(qm.ERR_CNT)
    assert e == 0, f"edge {b.edge}: ERR_CNT after a write of all ones = {e}, want 0 (any write clears)"


@cocotb.test()
async def test_regs__address_decode(dut):
    """18 位地址全部译码：整个地址空间读一遍（未定义读 0）；对未定义地址和高位别名写入，已定义寄存器不变。"""
    rng = random.Random(0x41444452)
    b = await new_bench(dut, check_idle_rdata=False)
    await b.config(ctrl=qm.ctrl_word(1, 1, 3), manual=2, vel_win=11, steps=9, per=4, cfg=qm.cfg_word(1, 2, 5),
                   phase=2, glitches=[qm.glitch_word(1, 2, 3, 0), qm.glitch_word(4, 0, 1, 1)],
                   illegals=[qm.illegal_word(3, 1)], init=qm.init_word(0x8000_0007, 0))
    await b.write(qm.GEN_CTRL, 1)
    await b.wait_done()
    defined = set(qm.DEFINED)
    snap = {a: b.m.read_reg(a) for a in qm.DEFINED}
    # 写未定义地址（0..255 中全部未定义的，加上每个已定义寄存器的 12 个高位别名，加随机 3000 个）
    targets = [a for a in range(256) if a not in defined]
    for a in qm.DEFINED:
        for k in range(6, 18):
            targets.append(a | (1 << k))
    targets += [rng.randrange(256, 1 << 18) for _ in range(3000)]
    for a in targets:
        if a in defined:
            continue
        await b.write(a, rng.getrandbits(64) | 1)     # 位 0 置 1：别名到 GEN_CTRL 会启动，到 INIT 会改位置
    for a in qm.DEFINED:
        v = await b.read(a)
        if a not in (qm.VEL_LAST, qm.STATUS):
            assert v == snap[a], f"edge {b.edge}: {name(a)} = {v:#x} after writes to undefined addresses, want unchanged {snap[a]:#x}"
    # 整个地址空间读一遍，背靠背
    nz = 0
    for a in range(1 << 18):
        v = await b.read(a)
        if a not in defined:
            assert v == 0, f"edge {b.edge}: undefined address {a:#x} read {v:#x}, want 0"
        elif v:
            nz += 1
    assert nz >= 10, f"only {nz} defined registers read nonzero in the sweep"
