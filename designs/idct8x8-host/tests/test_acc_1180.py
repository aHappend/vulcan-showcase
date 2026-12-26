"""ACC_1180：经寄存器总线在 idct8x8_host 上跑 IEEE 1180-1990 的完整流程。

(L,H) = (256,255)、(5,5)、(300,300)，每个范围正、负号各 10,000 块，共 60,000 块；每个 (L,H,符号) 集合的生成器都从
Rand(1) 开始（spec §7，与 IP 测试和上板 compute 同一约定）。每块：写 COEF0..COEF15（每槽 16 位补码，COEF15 最后写
即启动），下一沿起读 RES0..RES15（每沿一个访问，RES0 挂起到这块算完）。每个集合按 1180 的五项限值判定
（peak ≤ 1、pmse ≤ 0.06、omse ≤ 0.02、pme ≤ 0.015、ome ≤ 0.0015），最后全 0 块必须得全 0。
同时把每块的 16 个 RES 字与 spec §3 的逐位模型比（上板要求逐位相等），有不同就失败并给出第一个不同。
"""

from __future__ import annotations

import cocotb

import idct_model as M
from host_bus import Host, first_diff
from ref_idct import LIMITS, Rand, Stats, block

TOP = "idct8x8_host"
METRICS = {}

SETS = ((256, 255), (5, 5), (300, 300))
N_PER_SET = 10000


@cocotb.test()
async def test_acc_1180(dut):
    """IEEE 1180 六个集合各 10,000 块 + 全 0 块，经寄存器总线；每个集合五项限值；与 §3 模型逐位比。"""
    h = Host(dut)
    await h.start()
    mism = []          # 与 §3 模型不同的块：(集合, 块号, 槽, 读到, 期望)
    n_mism = 0
    allres = {}
    nblk = 0
    for lo, hi in SETS:
        for sign in (1, -1):
            name = f"{lo}_{hi}_{'p' if sign > 0 else 'n'}"
            rand = Rand(1)
            st = Stats()
            for j in range(N_PER_SET):
                F, ref = block(rand, lo, hi, sign)
                await h.write_block(M.coef_words(F))
                words, _ = await h.read_block()
                nblk += 1
                want = M.res_words(M.model(F))
                if words != want:
                    n_mism += 1
                    if len(mism) < 3:
                        k, g, w = first_diff(words, want)
                        mism.append(f"集合 {name} 块 {j}: f[{k // 8}][{k % 8}] 读到 {g}，§3 模型 {w}"
                                    f"（RES{k // 4} 读到 {words[k // 4]:#018x}，期望 {want[k // 4]:#018x}）")
                st.add(M.unpack_res(words), ref)
            r = st.result()
            allres[name] = r
            dut._log.info(f"IEEE 1180 集合 {name}: " + ", ".join(f"{k} {v:.6g}" for k, v in r.items())
                          + f"；累计与 §3 模型不同的块 {n_mism}")
            fails = st.failures()
            assert not fails, (f"IEEE 1180 集合 (L,H)=({lo},{hi}) 符号 {sign:+d}：超出限值 {fails}"
                               f"（限值 {LIMITS}，全部结果 {r}）；与 §3 模型不同的块 {n_mism}：{mism}")
            cnt, _ = await h.read(M.BLOCK_COUNT)
            assert cnt == nblk, f"集合 {name} 之后 BLOCK_COUNT 读到 {cnt}，应为已处理的块数 {nblk}"
    zero = [[0] * 8 for _ in range(8)]
    await h.write_block(M.coef_words(zero))
    words, _ = await h.read_block()
    assert words == [0] * 16, f"全 0 系数块的结果不是全 0：RES = {[hex(w) for w in words]}"
    assert n_mism == 0, f"{n_mism} 块的结果与 spec §3 的逐位模型不同（1180 限值都满足了），前几个：{mism}"
    for k in ("peak", "pmse", "omse", "pme", "ome"):
        METRICS[f"ieee1180_{k}_max"] = max(r[k] for r in allres.values())
    METRICS["blocks"] = nblk + 1
    dut._log.info(f"读延迟分布 {sorted(h.lat_hist.items())}，最大 {h.max_latency} 沿；共 {h.edge} 沿")
