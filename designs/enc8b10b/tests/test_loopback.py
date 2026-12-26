"""LOOPBACK：10 万字节随机字节流（约 10% 合法 K、约 1% 非法 K）经编码器直接送进解码器，
每个码组、解码出的字节和 K 标志、各错误计数都与参考模型（ref8b10b，IEEE 802.3 第 36 条）逐位相同。
单独成模块，mutate 时可以排除。只经 softreg 端口。METRICS["bytes_checked"] = 实际逐项比对过的字节数。"""

import random

import cocotb
from cocotb.clock import Clock

import ref8b10b as ref
from enc8b10b_model import CLEAR, CNT_CERR, CNT_DERR, CNT_KERR, POP, RD, STATUS, TOTAL, TX_BYTE, fields
from softreg_bus import IDLE, R, SoftRegBus, W

METRICS = {}
CHUNKS = 1563          # 1563 × 64 = 100,032 字节
SEED = 0x8B10B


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
async def test_loopback(dut):
    Clock(dut.clk, 10, unit="ns").start()
    bus = SoftRegBus(dut)
    await bus.reset(4)
    data = stream(CHUNKS * 64, SEED)
    n_legal_k = sum(1 for b in data if b >> 8 and (b & 0xFF) in ref.KTAB)
    n_illegal_k = sum(1 for b in data if b >> 8 and (b & 0xFF) not in ref.KTAB)
    assert 0.09 < n_legal_k / len(data) < 0.11 and 0.005 < n_illegal_k / len(data) < 0.015, \
        f"激励自检：合法 K {n_legal_k}、非法 K {n_illegal_k}，共 {len(data)}"
    res = await bus.run([R(STATUS), R(RD), W(RD, 0x300), W(CLEAR, 0xF)])
    assert [r[3] for r in res] == [0, 0], f"复位后 STATUS/RD 读得 {[r[3] for r in res]}，应为 0"
    rd = 0
    kerr = 0
    checked = 0
    for c in range(CHUNKS):
        chunk = data[c * 64:(c + 1) * 64]
        ops = [W(TX_BYTE, b) for b in chunk] + [IDLE, R(STATUS, f"第 {c} 段")] + \
              [R(POP, f"第 {c} 段第 {i} 字节（流中第 {c * 64 + i} 字节）") for i in range(64)] + \
              [R(CNT_CERR, f"第 {c} 段后"), R(CNT_DERR, f"第 {c} 段后"), R(CNT_KERR, f"第 {c} 段后")]
        res = await bus.run(ops)
        assert res[0][3] & 0x1FF == 64, f"第 {c} 段写完后 STATUS 读得 {res[0][3]:#x}，应 LEVEL=64、OVF=0"
        for i, (b, r) in enumerate(zip(chunk, res[1:65])):
            got = r[3]
            byte, k = b & 0xFF, b >> 8
            code, ke, nrd = ref.encode(byte, k, rd)
            dbyte, dk, ce, de, drd = ref.decode(code, rd)
            assert (dbyte, dk, ce, de, drd) == (byte, k and not ke, 0, 0, nrd)  # 码表自身的环回一致
            want = (1 << 31 | drd << 23 | nrd << 22 | ke << 21 | dk << 18 | dbyte << 10 | code)
            assert got == want, (f"流中第 {c * 64 + i} 字节 {b:#05x}（{ref.name(byte, k and not ke)}，编码前 "
                                 f"{'RD+' if rd else 'RD-'}）：条目 {got:#x} [{fields(got)}]，参考模型 {want:#x} "
                                 f"[{fields(want)}]")
            rd = nrd
            kerr += ke
            checked += 1
        cnt = [r[3] for r in res[65:68]]
        assert cnt == [0, 0, kerr], f"第 {c} 段后计数 CERR/DERR/KERR = {cnt}，参考模型 [0, 0, {kerr}]"
    res = await bus.run([R(TOTAL), R(RD), R(STATUS)])
    assert [r[3] for r in res] == [CHUNKS * 64, rd | rd << 1, 0], \
        f"流末 TOTAL/RD/STATUS 读得 {[r[3] for r in res]}，应为 {[CHUNKS * 64, rd | rd << 1, 0]}"
    assert checked >= 100000, f"只比对了 {checked} 个字节"
    METRICS["bytes_checked"] = checked
    dut._log.info(f"比对 {checked} 字节，合法 K {n_legal_k}，非法 K {n_illegal_k}，读 {bus.reads_checked} 次")
