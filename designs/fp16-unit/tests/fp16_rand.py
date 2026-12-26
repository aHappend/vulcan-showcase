"""RAND_ADD / RAND_SUB / RAND_MUL 共用的随机测试体（spec §7 的配额分布和种子）。"""

import time
from collections import Counter

from fp16_ref import random_ops, crosscheck, OPNAME, CATS
from fp16_bus import start_and_reset, FastOps, expected_words

N_OPS = 1_000_000


async def run_random(dut, op, seed, metrics, n=N_OPS):
    t0 = time.time()
    stim = random_ops(seed, n, op)
    cats = Counter(s[3] for s in stim)
    ops = [s[:3] for s in stim]
    # 参考模型自检：整数实现与有理数实现的结果和标志一致（全部 n 次）；numpy 结果位核对见 tests/check_ref.py（compute）
    nn, nf = crosscheck(ops, 1, with_numpy=False)
    want = expected_words(ops)
    flags = Counter()
    for w in want:
        f = (w >> 16) & 0xF
        for name, m in (("NX", 1), ("UF", 2), ("OF", 4), ("NV", 8)):
            if f & m:
                flags[name] += 1
    dut._log.info(f"RAND {OPNAME[op]}：种子 {seed:#x}，{n} 次；各类别 " +
                  "，".join(f"{c}={cats[c]}" for c in CATS) +
                  f"；期望标志次数 {dict(flags)}；参考模型自检（整数 vs 有理数）{nf} 次一致，{time.time() - t0:.1f}s")
    assert cats["U"] >= (n + 1) // 2, f"U 类 {cats['U']} 次，少于一半"
    await start_and_reset(dut)
    fo = FastOps(dut)
    t1 = time.time()
    done = await fo.run(ops, want, f"RAND_{OPNAME[op]}")
    metrics["ops"] = done
    dut._log.info(f"RAND {OPNAME[op]}：比对通过 {done} 次，额外轮询 {fo.polls_extra} 次，仿真 {time.time() - t1:.1f}s")
