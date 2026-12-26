"""RATE：START 被接受的沿 S 到 STATUS.DONE 置 1 的沿 D，D − S − LEN 不超过 16（合同；spec 要 ≤ 12）。
从沿 S+1 起每拍一个 STATUS 读（spec §2：读延迟固定 2、可流水；快照规则），读在沿 T 第一次见 DONE=1 则 D = T−1。
在 LEN=1、1024、4096 上，每个 LEN 两种权重和请求，取最大的超出量；授权也和参考模型比对。"""
import random

import cocotb

import wrr_bench as B
import wrr_model as M

METRICS = {}


def rate_cases():
    rng = random.Random(0x57524152_0A7E)
    cs = []
    for L in (1, 1024, 4096):
        cs.append(M.Case(f"rate_allreq_{L}", [rng.randint(1, 15) for _ in range(8)], [0xFF] * L))
        cs.append(M.Case(f"rate_random_{L}", [rng.randint(0, 15) for _ in range(7)] + [3],
                         [rng.getrandbits(8) for _ in range(L)]))
    return cs


@cocotb.test()
async def test_rate(dut):
    bus = await B.start(dut)
    worst = None
    seen = {}
    for c in rate_cases():
        L = len(c.reqs)
        S, D, sts, r = await B.run_timed(bus, c, extra=64)
        assert D is not None, (
            f"case {c.name} (LEN={L}): START written at edge {S}, STATUS.DONE not seen in the {L + 64} reads "
            f"of edges {S + 1}..{S + L + 64}: overhead > 63 cycles (contract RATE: <= 16); last STATUS {sts[-1]:#x}")
        O = D - S - L
        dut._log.info(f"RATE {c.name}: START at edge {S}, DONE at edge {D}, D-S-LEN = {O}")
        seen.setdefault(L, []).append(O)
        worst = O if worst is None else max(worst, O)
        want = M.arbitrate(c.weights, c.reqs)
        B.check_run(c, r, want)
        assert O <= 16, (f"case {c.name} (LEN={L}): START accepted at edge {S}, DONE first set at edge {D}: "
                         f"D-S-LEN = {O} cycles, contract RATE allows at most 16")
    METRICS["overhead_cycles"] = worst
    note = "" if worst <= 12 else " (above spec §5's 12, within the contract's 16)"
    dut._log.info(f"RATE: D-S-LEN per LEN {seen}; max {worst}{note}")
