"""Builder 自己的 bench（不证明任何需求）：rvc_expand 顶层经 softreg 寄存器总线。
- 锚点：spec/anchors.json 的 64 个手算编码；
- 穷举 65536 个编码：RESULT 与 IP 的 ref_rvc.py（旁证）相同，illegal 与按 spec §5 非法总表直接写的判定相同；
- 寄存器映射与总线时序：复位值、读延迟 1 拍、rvalid 恰一拍、rvalid 低时 rdata=0、同拍读写返回旧值、
  18 位全译码、只读写无效、WR_COUNT 每写 +1、复位期间读写被忽略、复位拍 rdata/rvalid 为 0。
总线在 clk 下降沿驱动和采样（寄存器在上升沿更新）。"""

from __future__ import annotations

import json

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from ref_rvc import expand

TOP = "rvc_expand"
READS = ["spec/anchors.json"]

ID_VALUE = 0x5256434558500001


def spec_illegal(h: int) -> bool:
    """spec/architecture.md §5 的非法总表，逐条照写。"""
    q, f3, b12 = h & 3, (h >> 13) & 7, (h >> 12) & 1
    rd, rs2 = (h >> 7) & 31, (h >> 2) & 31
    if q == 3:
        return True
    if q == 0:
        return (f3 == 0 and (h >> 5) & 0xFF == 0) or f3 == 4 or f3 in (1, 3, 5, 7)
    if q == 1:
        if f3 == 3 and b12 == 0 and rs2 == 0:          # C.ADDI16SP / C.LUI 立即数为 0
            return True
        if f3 == 4 and (h >> 10) & 3 in (0, 1) and b12:
            return True
        if f3 == 4 and (h >> 10) & 7 == 7:
            return True
        return False
    if f3 == 0 and b12:
        return True
    if f3 == 2 and rd == 0:
        return True
    if f3 in (1, 3, 5, 7):
        return True
    return f3 == 4 and b12 == 0 and rs2 == 0 and rd == 0


def want_result(h: int) -> int:
    w, ill = expand(h, 32, False, False)
    return (h << 48) | (int(ill) << 32) | w


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await FallingEdge(dut.clk)
        assert int(dut.reg_rvalid.value) == 0 and int(dut.reg_rdata.value) == 0
    dut.rst_n.value = 1


async def cycle(dut, read=None, write=None):
    """在下一个上升沿发出读（地址）和/或写（地址, 数据）；返回下一个周期的 (rvalid, rdata)。"""
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    addr = 0
    if write is not None:
        dut.reg_write.value = 1
        addr, data = write
        dut.reg_wdata.value = data
    if read is not None:
        dut.reg_read.value = 1
        if write is not None:
            assert read == addr
        addr = read
    dut.reg_addr.value = addr
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    return int(dut.reg_rvalid.value), int(dut.reg_rdata.value)


async def rd(dut, addr):
    v, d = await cycle(dut, read=addr)
    assert v == 1, f"read {addr:#x}: no rvalid in the next cycle"
    v2, d2 = await cycle(dut)
    assert v2 == 0 and d2 == 0, f"read {addr:#x}: rvalid {v2} rdata {d2:#x} a second cycle"
    return d


@cocotb.test()
async def test_spec_tables(dut):
    """不碰 RTL：ref_rvc 与 §5 非法总表、锚点三者一致。"""
    with open("../spec/anchors.json") as f:
        anchors = json.load(f)["anchors"]
    for a in anchors:
        h = int(a["insn16"], 16)
        assert want_result(h) == int(a["result"], 16), f"anchor {h:#06x}"
    bad = [h for h in range(1 << 16) if expand(h, 32, False, False)[1] != spec_illegal(h)]
    assert not bad, f"{len(bad)} differ, first {[hex(b) for b in bad[:8]]}"
    n_ill = sum(spec_illegal(h) for h in range(1 << 16))
    dut._log.info(f"illegal encodings: {n_ill}")
    await setup(dut)


@cocotb.test()
async def test_anchors_bus(dut):
    await setup(dut)
    with open("../spec/anchors.json") as f:
        anchors = json.load(f)["anchors"]
    for a in anchors:
        h = int(a["insn16"], 16)
        await cycle(dut, write=(1, h))
        got = await rd(dut, 2)
        assert got == int(a["result"], 16), f"{h:#06x}: {got:#018x} != {a['result']}"


@cocotb.test()
async def test_exhaustive(dut):
    """背靠背：沿 k 写 INSN=h（高位带垃圾），沿 k+1 读 RESULT，下一周期比较。"""
    await setup(dut)
    order = list(range(1, 1 << 16)) + [0]
    bad = []
    for h in order:
        v, d = await cycle(dut, write=(1, h | 0xABCD_0000_0000_0000))
        assert v == 0 and d == 0
        v, d = await cycle(dut, read=2)
        assert v == 1
        if d != want_result(h):
            bad.append(f"{h:#06x}: {d:#018x} != {want_result(h):#018x}")
            if len(bad) > 8:
                break
    assert not bad, "; ".join(bad)
    # WR_COUNT = 65536
    assert await rd(dut, 3) == 65536


@cocotb.test()
async def test_regmap(dut):
    await setup(dut)
    # 复位值
    assert await rd(dut, 0) == ID_VALUE
    assert await rd(dut, 1) == 0
    assert await rd(dut, 2) == 0x0000000100000000
    assert await rd(dut, 3) == 0
    # INSN 高位忽略
    await cycle(dut, write=(1, 0xFFFF_FFFF_FFFF_852E))
    assert await rd(dut, 1) == 0x852E
    assert await rd(dut, 2) == want_result(0x852E)
    assert await rd(dut, 3) == 1
    # 只读寄存器、其余地址写无效
    for a in (0, 2, 3, 4, 0x10001, 0x20002, 0x3FFFF, 0x20001):
        await cycle(dut, write=(a, 0x1234_5678_9ABC_DEF0))
    assert await rd(dut, 0) == ID_VALUE
    assert await rd(dut, 1) == 0x852E
    assert await rd(dut, 3) == 1
    # 18 位全译码：别名读 0
    for a in (4, 5, 0x10000, 0x10001, 0x10002, 0x10003, 0x20002, 0x3FFFC, 0x3FFFF):
        assert await rd(dut, a) == 0, f"addr {a:#x}"
    # 写后下一拍读到新值
    await cycle(dut, write=(1, 0x0005))
    v, d = await cycle(dut, read=2)
    assert v == 1 and d == want_result(0x0005)
    # 同拍读写（总线只有一个 reg_addr，读写同址）：写 INSN 并读 INSN，读旧值
    assert await rd(dut, 3) == 2
    v, d = await cycle(dut, read=1, write=(1, 0x1234))
    assert v == 1 and d == 0x0005
    assert await rd(dut, 1) == 0x1234
    assert await rd(dut, 3) == 3
    # 背靠背读：每拍都应答
    for a in (0, 1, 2, 3, 7, 0):
        v, d = await cycle(dut, read=a)
        assert v == 1
    v, d = await cycle(dut)
    assert v == 0 and d == 0
    # 复位期间读写被忽略，复位后各寄存器回到复位值
    dut.rst_n.value = 0
    v, d = await cycle(dut, write=(1, 0x4444))
    assert v == 0 and d == 0
    v, d = await cycle(dut, read=0)
    assert v == 0 and d == 0
    dut.rst_n.value = 1
    v, d = await cycle(dut)
    assert v == 0 and d == 0
    assert await rd(dut, 1) == 0
    assert await rd(dut, 3) == 0
    assert await rd(dut, 2) == 0x0000000100000000
    # 复位拉低的那一拍，rvalid_q=1 时 rdata/rvalid 也为 0
    dut.reg_read.value = 1
    dut.reg_addr.value = 0
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    assert int(dut.reg_rvalid.value) == 1
    dut.rst_n.value = 0
    from cocotb.triggers import Timer
    await Timer(1, unit="ns")
    assert int(dut.reg_rvalid.value) == 0 and int(dut.reg_rdata.value) == 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)
