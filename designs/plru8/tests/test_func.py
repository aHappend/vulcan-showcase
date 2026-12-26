"""FUNC：经寄存器总线的随机混合访问，每次读都与参考模型逐次相同；写的效果下一拍就可见。

激励（固定种子，与 cocotb 的种子无关）：ACCESS 写（组号/路号随机，未用位放随机垃圾）、SEL 写、
REPL_SEL / STATE_SEL / REPL[s] / STATE[s] / ACCESS / SEL / 计数器 / ID 读、CLEAR、未定义地址和
RO 地址的读写；时间上背靠背（间隔 0）占多数，写后下一拍读同一组、同拍读写同一地址（spec 5.1）
按比例插入；组号分段取：均匀、集中打同一组、相邻组、位边界组（0,1,31,32,62,63）。
台架（plru_bench）对每一次读与模型比对；测试结束时再检查激励覆盖（每种状态 x 路号的转移都走到过）。
"""

import random

import cocotb

from plru_bench import Bus
from plru_model import (A_ACCESS, A_ACCESS_COUNT, A_CLEAR, A_CLEAR_COUNT, A_ID, A_REPL0, A_REPL_SEL,
                        A_SEL, A_STATE0, A_STATE_SEL, DEFINED, NSETS, RO_ADDRS, access_wdata)

N_OPS = 150_000
SEED = 0x743F_0001
BOUNDARY_SETS = (0, 1, 31, 32, 62, 63)


def random_undefined(r):
    while True:
        k = r.random()
        if k < 0.4:   # 已定义地址的高位别名
            a = r.choice(sorted(DEFINED)) | (1 << r.randrange(8, 18))
        elif k < 0.7:  # 低端空洞 0x008..0x03F、0x0C0..0x0FF
            a = r.choice((r.randrange(0x008, 0x040), r.randrange(0x0C0, 0x100)))
        else:
            a = r.getrandbits(18)
        if a not in DEFINED:
            return a


class SetPicker:
    """组号分段：均匀 / 一个热点组 / 相邻组（含回绕）/ 位边界组。"""

    def __init__(self, r):
        self.r = r
        self.left = 0
        self.mode = "uniform"
        self.base = 0

    def pick(self):
        r = self.r
        if self.left == 0:
            self.mode = r.choices(("uniform", "hot", "adjacent", "boundary"), (5, 2, 2, 1))[0]
            self.left = r.randrange(50, 600)
            self.base = r.randrange(NSETS)
        self.left -= 1
        if self.mode == "hot":
            return self.base
        if self.mode == "adjacent":
            return (self.base + r.randrange(4)) % NSETS
        if self.mode == "boundary":
            return r.choice(BOUNDARY_SETS)
        return r.randrange(NSETS)


@cocotb.test()
async def test_func(dut):
    r = random.Random(SEED)
    bus = Bus(dut, noise_seed=SEED + 1)
    await bus.start()
    m = bus.m
    picker = SetPicker(r)
    cov = {"write_then_read_next": 0, "back_to_back_reads": 0, "same_cycle_rw": 0, "clear_then_access_next": 0,
           "clear_then_read_next": 0, "sel_then_selread_next": 0, "undefined_rw": 0, "ro_write": 0}
    trans = set()        # (旧状态, 路号) 转移
    last_was_read = False

    async def gap():
        k = r.random()
        n = 0 if k < 0.6 else 1 if k < 0.85 else r.randrange(2, 6) if k < 0.95 else r.randrange(6, 40)
        await bus.idle(n)
        return n

    ops = 0
    while ops < N_OPS:
        k = r.random()
        same = r.random() < 0.03      # 同拍读写同一地址
        if k < 0.36:
            s, w = picker.pick(), r.randrange(8)
            if r.random() < 0.15:     # 未命中：主机先读替换路号，再访问那一路
                w = await bus.read(A_REPL0 + s)
                ops += 1
            trans.add((m.state[s], w))
            junk = r.getrandbits(64) if r.random() < 0.5 else 0
            wd = access_wdata(s, w, junk)
            await bus.step(rd=A_ACCESS if same else None, wr=(A_ACCESS, wd))
            cov["same_cycle_rw"] += same
            ops += 1
            if r.random() < 0.6:      # 写后下一拍读这一组
                a = r.choice((A_REPL0 + s, A_STATE0 + s, A_ACCESS, A_ACCESS_COUNT))
                if m.sel == s and r.random() < 0.5:
                    a = r.choice((A_REPL_SEL, A_STATE_SEL))
                await bus.step(rd=a)
                cov["write_then_read_next"] += 1
                ops += 1
                last_was_read = True
                continue
        elif k < 0.41:
            s = picker.pick()
            await bus.step(rd=A_SEL if same else None, wr=(A_SEL, (r.getrandbits(64) & ~0x3F) | s))
            cov["same_cycle_rw"] += same
            ops += 1
            if r.random() < 0.6:
                await bus.step(rd=r.choice((A_REPL_SEL, A_STATE_SEL, A_SEL)))
                cov["sel_then_selread_next"] += 1
                ops += 1
                last_was_read = True
                continue
        elif k < 0.705:
            s = picker.pick()
            a = r.choices((A_REPL0 + s, A_STATE0 + s, A_REPL_SEL, A_STATE_SEL, A_ACCESS, A_SEL,
                           A_ACCESS_COUNT, A_CLEAR_COUNT, A_ID, A_CLEAR),
                          (24, 18, 10, 10, 4, 3, 3, 2, 1, 1))[0]
            await bus.step(rd=a)
            cov["back_to_back_reads"] += last_was_read
            ops += 1
            last_was_read = True
            if r.random() < 0.5:
                continue              # 背靠背读
        elif k < 0.71:
            await bus.step(rd=A_CLEAR if same else None, wr=(A_CLEAR, r.getrandbits(64)))
            cov["same_cycle_rw"] += same
            ops += 1
            nxt = r.random()
            if nxt < 0.4:
                s, w = picker.pick(), r.randrange(8)
                trans.add((0, w))
                await bus.step(wr=(A_ACCESS, access_wdata(s, w)))
                await bus.step(rd=A_STATE0 + s)
                cov["clear_then_access_next"] += 1
                ops += 2
            elif nxt < 0.8:
                await bus.step(rd=r.choice((A_REPL0 + picker.pick(), A_STATE0 + picker.pick(), A_STATE_SEL,
                                            A_CLEAR_COUNT)))
                cov["clear_then_read_next"] += 1
                ops += 1
        elif k < 0.97:
            a = random_undefined(r)
            if r.random() < 0.5:
                await bus.step(rd=a)
            else:
                await bus.step(rd=a if same else None, wr=(a, r.getrandbits(64)))
            cov["undefined_rw"] += 1
            ops += 1
        else:
            a = r.choice(RO_ADDRS)
            await bus.step(rd=a if same else None, wr=(a, r.getrandbits(64)))
            cov["ro_write"] += 1
            ops += 1
        last_was_read = False
        await gap()

    # 收尾：读回 64 组全部状态和替换路号，以及其余寄存器
    await bus.read_many([A_STATE0 + s for s in range(NSETS)] + [A_REPL0 + s for s in range(NSETS)]
                        + [A_ACCESS, A_SEL, A_ACCESS_COUNT, A_CLEAR_COUNT, A_REPL_SEL, A_STATE_SEL, A_ID])
    await bus.idle(4)

    dut._log.info(f"test_func: {ops} 次总线操作，{bus.edge} 拍，读 {bus.reads_issued} 次，"
                  f"应答延迟 {bus.lat_min}..{bus.lat_max} 拍，ACCESS_COUNT={m.acount}，CLEAR_COUNT={m.ccount}，"
                  f"转移覆盖 {len(trans)}/1024，{cov}")
    assert bus.rvalids == bus.reads_issued, (
        f"发出读 {bus.reads_issued} 次，收到 rvalid {bus.rvalids} 次：每次读应恰好一个 rvalid")
    # 激励自身的覆盖（与设计无关；种子固定，作为对激励的自检）
    assert len(trans) == 1024, f"激励只走到 {len(trans)}/1024 种（状态, 路号）转移"
    for name, n in cov.items():
        assert n > 100, f"激励覆盖不足：{name} 只有 {n} 次"
