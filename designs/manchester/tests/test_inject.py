"""INJECT：顶层 manchester，回环里按 FLIP0..7 翻转半位，接收结果与参考模型（spec §5、§6）逐位相同。

每帧之后：按模型逐条读 RX_LEN、逐字节读 RX_DATA，读全部计数器、STATUS、RX_LEVEL 与模型比较。
保证条件内的帧另按合同直接核对：字节数不变、被翻的位记 0、其余位不变、CNT_INVALID 恰好加翻转个数。
条件外：起始位、最后一个数据位、越界（含 32768+帧内位置，低 15 位落在帧内）、重复位置、相邻、同一位两个半位、
只有禁用的寄存器、8 个随机、平段（造出恰好 4..7 个半位的无跳变段，5 个半位 = 2.5D 区分帧结束门限 E）。
另查 FLIP 和 DIV 在 TX_START 时快照：帧进行中改写只对下一帧起作用。
"""
import random

import cocotb

import inject_cases as ic
import mc_model as m
from mc_tb import R, check_counters, drain_rx, rand_data, send_frame, top_setup, wait_idle

TOP = "manchester"


async def compare_after(bus, model, what):
    await bus.read_expect(R["RX_LEVEL"], model.read(R["RX_LEVEL"]), what=what)
    await drain_rx(bus, model, what=what)
    for c in ("CNT_INVALID", "CNT_RX_FRAMES", "CNT_RESID", "CNT_RX_BYTES", "CNT_RX_DROP", "CNT_TX_FRAMES"):
        await bus.read_expect(R[c], model.cnt[c], what=what)
    await bus.read_expect(R["STATUS"], model.status(), what=what)


@cocotb.test()
async def test_inject(dut):
    rng = random.Random(random.getrandbits(64))
    tb, bus = await top_setup(dut)
    model = m.Top()

    plan = []
    for kind in ic.KINDS:
        reps = 40 if kind == "guaranteed" else 16
        for _ in range(reps):
            D = rng.choice([16, 16, 17, 17, 18, 19, 20, 33, 100])
            N = rng.choice([1, 1, 2, 3, rng.randint(1, 12), rng.randint(13, 64)])
            plan.append((kind, D, N))
    plan += [("guaranteed", 16, 1024), ("guaranteed", 17, 1024), ("random8", 16, 1024), ("adjacent", 17, 300)]
    plan += [("guaranteed", 65535, 1)]
    rng.shuffle(plan)

    stats = {"frames": 0, "rx_frames": 0, "split": 0, "n0": 0, "resid": 0, "inv": 0, "short": 0}
    tags_seen = {}
    for i, (kind, D, N) in enumerate(plan):
        data = rand_data(rng, N)
        flips = None
        if kind == "flat":
            flips = ic.make_flat(rng, data, rng.choice([4, 5, 5, 6, 7]))
        if flips is None:
            flips = ic.make(rng, "random8" if kind == "flat" else kind, N)
        for t in ic.classify(N, flips, data):
            tags_seen[t] = tags_seen.get(t, 0) + 1
        inv0 = model.cnt["CNT_INVALID"]
        what = f"帧 {i}（{kind}，D={D}，N={N}，翻转 {[(p, e) for p, e in flips if e]}）："
        info = await send_frame(tb, bus, model, D, data, flips, what=what)
        gbits = m.flips_guaranteed(N, flips)
        if gbits is not None:
            want, k = m.guaranteed_expect(data, gbits)
            assert len(info["rx"]) == 1 and info["rx"][0]["bytes"] == want and info["invalid"] == k, \
                "测试内部错误：模型与合同的保证条件不一致"
            await bus.read_expect(R["CNT_INVALID"], (inv0 + k) & m.MASK32,
                                  what=what + f"保证条件内 {k} 个翻转，CNT_INVALID 应恰好加 {k}：")
        await compare_after(bus, model, what)
        stats["frames"] += 1
        stats["rx_frames"] += len(info["rx"])
        stats["split"] += len(info["rx"]) > 1
        stats["n0"] += sum(f["n"] == 0 for f in info["rx"])
        stats["resid"] += sum(f["r"] > 0 for f in info["rx"])
        stats["short"] += len(info["rx"]) != 1 or info["rx"][0]["n"] != N
        stats["inv"] += info["invalid"]
        if i % 16 == 15:
            bus.check("INJECT：")

    # FLIP、DIV 在 TX_START 时快照
    for D, D2 in ((16, 17), (20, 33)):
        N = 4
        data = rand_data(rng, N)
        flips_a = [(2 * 3, 1)] + [(0, 0)] * 7
        flips_b = [(2 * 5 + 1, 1), (2 * 9, 1), (1, 1)] + [(0, 0)] * 5
        for a, v in [(R["CLEAR"], 1), (R["CTRL"], 1), (R["DIV"], D)] + [
                (R[f"FLIP{k}"], p | (e << 16)) for k, (p, e) in enumerate(flips_a)]:
            await bus.write(a, v)
            model.write(a, v)
        for b in data + data:
            await bus.write(R["TX_DATA"], b)
            model.write(R["TX_DATA"], b)
        await bus.write(R["TX_START"], N)
        assert model.write(R["TX_START"], N) == 0
        # 帧进行中改 FLIP 和 DIV（隔开 8 拍，不依赖快照在 w 还是 u_core 接受沿 w+1/w+2）
        await tb.skip(8)
        for k, (p, e) in enumerate(flips_b):
            await bus.write(R[f"FLIP{k}"], p | (e << 16))
            model.write(R[f"FLIP{k}"], p | (e << 16))
        await bus.write(R["DIV"], D2)
        model.write(R["DIV"], D2)
        await wait_idle(tb, bus, max(D, D2), N, what="快照：")
        info = model.run_frame()
        await bus.read_expect(R["TX_DIV_ACTIVE"], D, what=f"帧中改 DIV={D2} 后，本帧（D={D}）的 TX_DIV_ACTIVE ")
        await compare_after(bus, model, what=f"帧中改写 FLIP/DIV，本帧仍按开始时的 D={D} 和 FLIP 快照：")
        # 下一帧用改写后的值
        await bus.write(R["TX_START"], N)
        assert model.write(R["TX_START"], N) == 0
        await wait_idle(tb, bus, D2, N, what="快照下一帧：")
        model.run_frame()
        await bus.read_expect(R["TX_DIV_ACTIVE"], D2, what="下一帧 ")
        await compare_after(bus, model, what=f"下一帧按改写后的 D={D2} 和 FLIP：")

    await check_counters(bus, model, what="INJECT 结束 ")
    bus.check("INJECT：")
    dut._log.info(f"INJECT：{stats}；类别 {tags_seen}")
    for t in ("guaranteed", "start", "last", "out_of_range", "duplicate", "adjacent", "both_halves", "none",
              "flat5+", "out_of_range_low15_in_frame"):
        assert tags_seen.get(t, 0) >= 5, f"测试内部错误：类别 {t} 只有 {tags_seen.get(t, 0)} 帧"
    assert stats["split"] > 0 and stats["resid"] > 0 and stats["short"] > 0, f"测试内部错误：条件外的结果太少 {stats}"
