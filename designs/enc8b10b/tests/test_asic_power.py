"""ASIC_POWER 的负载（spec/architecture.md §9）：随机字节流环回，在 RTL 和 10 ns 详细布线的门级网表上都能跑。
只经端口驱动和读取；测试从时钟上升沿开始（时钟在测试开始时起振，先为高）、在上升沿结束。
METRICS["bytes"] = 实际比对过的条目数（16 × 64 = 1,024）。"""

import random

import cocotb
from cocotb.clock import Clock

import ref8b10b as ref
from enc8b10b_model import CLEAR, CNT_CERR, CNT_DERR, CNT_KERR, POP, RD, STATUS, TX_BYTE, fields
from softreg_bus import IDLE, R, SoftRegBus, W

METRICS = {}
BURSTS = 16
SEED = 0x50DE


def stream(n, seed):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        r = rng.random()
        if r < 0.10:
            out.append(rng.choice(ref.LEGAL_K) | 0x100)
        elif r < 0.11:
            out.append(rng.choice(ref.ILLEGAL_K) | 0x100)
        else:
            out.append(rng.randrange(256))
    return out


@cocotb.test()
async def test_asic_power(dut):
    Clock(dut.clk, 10, unit="ns").start(start_high=True)
    bus = SoftRegBus(dut)
    await bus.reset(4)
    data = stream(BURSTS * 64, SEED)
    await bus.run([W(RD, 0x300), W(CLEAR, 0xF)], drain=False)
    rd, kerr, checked = 0, 0, 0
    for c in range(BURSTS):
        chunk = data[c * 64:(c + 1) * 64]
        ops = [W(TX_BYTE, b) for b in chunk] + [IDLE, IDLE, R(STATUS, f"第 {c} 突发")] + \
              [R(POP, f"第 {c} 突发第 {i} 字节") for i in range(64)] + \
              [R(CNT_CERR), R(CNT_DERR), R(CNT_KERR)] + [IDLE] * 4
        res = await bus.run(ops, drain=False)
        if c == BURSTS - 1:
            await bus.drain()
        else:
            # 下一突发开始前，上一突发的读都已应答（读延迟 1 拍，空 4 拍足够）
            assert not bus.pending, f"第 {c} 突发的读在 4 个空拍后仍有 {len(bus.pending)} 个没应答"
        assert res[0][3] & 0x1FF == 64, f"第 {c} 突发后 STATUS 读得 {res[0][3]:#x}，应 LEVEL=64、OVF=0"
        for i, (b, r) in enumerate(zip(chunk, res[1:65])):
            byte, k = b & 0xFF, b >> 8
            code, ke, nrd = ref.encode(byte, k, rd)
            dk = int(bool(k) and not ke)
            want = (1 << 31 | nrd << 23 | nrd << 22 | ke << 21 | dk << 18 | byte << 10 | code)
            assert r[3] == want, (f"第 {c} 突发第 {i} 字节 {b:#05x}：条目 {r[3]:#x} [{fields(r[3])}]，"
                                  f"参考模型 {want:#x} [{fields(want)}]")
            rd = nrd
            kerr += ke
            checked += 1
        cnt = [r[3] for r in res[65:68]]
        assert cnt == [0, 0, kerr], f"第 {c} 突发后计数 CERR/DERR/KERR = {cnt}，参考模型 [0, 0, {kerr}]"
    assert checked == BURSTS * 64
    METRICS["bytes"] = checked
    await bus.end_on_rising_edge()
