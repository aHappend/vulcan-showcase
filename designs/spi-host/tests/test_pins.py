"""PINS：在 spi_core（u_spi）的端口上逐沿检查（合同 PINS；spec 第 2、3 节 P-1..P-10）。

TOP 是 spi_core（spec 1：各模块无参数，单独作 TOP 就是 u_spi 在 spi_host 里的样子）。
台架按 pins_plan 预先算好的时间线驱动全部输入（配置、tx_valid/tx_data、rx_ready、miso），后台记录
sck、mosi、cs_n、busy、rx_valid 的每次变化（必须在 clk 上升沿）和 tx_ready 在每个沿被采样到的值，
每 200 帧与对端模型的期望变化表逐项比对（等价于逐拍比对每个输出）。
miso 只在周期 [A_j-1, A_j) 给对端第 j 位，紧邻的周期给反码，其他周期随机，所以采样沿错一拍就收错。
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Timer, ReadOnly
from cocotb.utils import get_sim_time

import pins_plan as P

TOP = "spi_core"
METRICS = {}

CHECK_FIRST = 5
CHECK_EVERY = 200
STRICT = ("sck", "mosi", "cs_n", "busy", "rx_valid")


def t_ps():
    return round(get_sim_time("ps"))


@cocotb.test()
async def test_pins(dut):
    plan = P.build()
    log = dut._log
    log.info(f"PINS 计划：{len(plan.frames)} 帧（随机 {plan.n_random}），{plan.cycles} 拍，"
             f"{len(plan.inputs)} 个输入事件；{plan.stats}")
    for k, want in (("div", 256), ("setup", 255), ("hold", 255), ("mode", 4), ("n", 3), ("lsb", 2), ("cs", 4)):
        assert len(plan.cov[k]) == want, f"计划自检：{k} 只覆盖了 {len(plan.cov[k])} 种值，应为 {want}"

    h = {"cpol": dut.cfg_cpol, "cpha": dut.cfg_cpha, "len": dut.cfg_len, "lsb": dut.cfg_lsb_first,
         "div": dut.cfg_div, "setup": dut.cfg_setup, "hold": dut.cfg_hold, "cs": dut.cfg_cs}
    lencode = {8: 0, 16: 1, 32: 2}

    def drive_cfg(c):
        h["cpol"].value = c.cpol
        h["cpha"].value = c.cpha
        h["len"].value = lencode[c.n]
        h["lsb"].value = c.lsb
        h["div"].value = c.div
        h["setup"].value = c.setup
        h["hold"].value = c.hold
        h["cs"].value = c.cs

    # 时刻 0：复位中，cfg_cpol=1（检查复位时 sck 仍为 0）
    dut.rst_n.value = 0
    drive_cfg(plan.init_cfg)
    dut.tx_valid.value = 0
    dut.tx_data.value = 0
    dut.rx_ready.value = 1
    dut.miso.value = 0
    Clock(dut.clk, 10, unit="ns").start(start_high=False)

    act = {k: [] for k in STRICT}
    act_rx = []
    raw_txr = []
    bad = []

    async def mon(name):
        sig = getattr(dut, name)
        lst = act[name]
        shift = plan.amb_ends if name == "sck" else None
        while True:
            await sig.value_change
            t = t_ps()
            v = sig.value
            if t < P.R0 * 10000:
                continue        # 复位释放之前（初始化、复位中）的变化不计；复位值另在 10*R0-3 ns 检查
            if not v.is_resolvable:
                bad.append(f"{name} 在 {t / 1000} ns 变成 {v}（X/Z）")
                continue
            if (t - 5000) % 10000:
                bad.append(f"{name} 在 {t / 1000} ns 变化，不在 clk 上升沿（应为寄存器输出）")
                continue
            e = (t - 5000) // 10000
            if e < P.R0:
                continue
            if shift is not None and e in shift:
                e += 1      # 帧末 e_end 上装入新 cfg_cpol 与 e_end+1 上装入等同（帧外的 sck 变化）
            lst.append((e, int(v)))
            if name == "rx_valid" and int(v) == 1:
                await ReadOnly()
                d = dut.rx_data.value
                act_rx.append((e, int(d) if d.is_resolvable else -1))

    async def mon_txr():
        sig = dut.tx_ready
        while True:
            await sig.value_change
            v = sig.value
            raw_txr.append((t_ps(), int(v) if v.is_resolvable else -1))

    for k in STRICT:
        cocotb.start_soon(mon(k))
    cocotb.start_soon(mon_txr())

    # ---- P-1 复位值（复位中、最后一个复位沿之后）
    await Timer(10 * P.R0 - 3, unit="ns")
    await ReadOnly()
    rv = {}
    for k in ("cs_n", "sck", "mosi", "tx_ready", "rx_valid", "busy"):
        v = getattr(dut, k).value
        rv[k] = int(v) if v.is_resolvable else None
    want = {"cs_n": 0xF, "sck": 0, "mosi": 0, "tx_ready": 0, "rx_valid": 0, "busy": 0}
    assert rv == want, f"P-1：复位中（沿 {P.R0 - 1} 之后）输出 {rv}，应为 {want}"
    await Timer(3, unit="ns")
    dut.rst_n.value = 1        # 时刻 10*R0：沿 R0 起不在复位中

    # ---- 比对
    ptr = {k: 0 for k in STRICT}
    ptr_a = {k: 0 for k in STRICT}
    st = {"rx_e": 0, "rx_a": 0, "txr_e": 0, "txr_a": 0, "txr_init_ok": False}
    txr_s = []   # tx_ready 按被采样沿折叠后的变化表
    txr_raw_i = [0]

    def fmt(name, v):
        return f"{v:#x}" if name == "cs_n" else str(v)

    def cmp(name, exp, act_l, ie, ia, upto):
        while True:
            e = exp[ie] if ie < len(exp) and exp[ie][0] <= upto else None
            a = act_l[ia] if ia < len(act_l) and act_l[ia][0] <= upto else None
            if e is None and a is None:
                return ie, ia
            if e != a:
                if a is None or (e is not None and e[0] < a[0]):
                    msg = (f"{name}：期望在 {P.describe(plan, e[0])} 变为 {fmt(name, e[1])}，"
                           f"实际没有在该沿变化"
                           + (f"（实际下一次变化：沿 {a[0]} 变为 {fmt(name, a[1])}）" if a else ""))
                elif e is None or a[0] < e[0]:
                    msg = (f"{name}：实际在 {P.describe(plan, a[0])} 变为 {fmt(name, a[1])}，"
                           f"期望不变" + (f"（期望下一次变化：沿 {e[0]} 变为 {fmt(name, e[1])}）" if e else ""))
                else:
                    msg = (f"{name}：在 {P.describe(plan, e[0])} 期望 {fmt(name, e[1])}，实际 {fmt(name, a[1])}")
                assert False, msg
            ie += 1
            ia += 1

    def fold_txr():
        i = txr_raw_i[0]
        while i < len(raw_txr):
            t, v = raw_txr[i]
            e = (t - 5000) // 10000 + 1      # 这次变化第一次被哪个沿采样
            if txr_s and txr_s[-1][0] == e:
                txr_s.pop()
            prev = txr_s[-1][1] if txr_s else 0
            if v != prev:
                txr_s.append((e, v))
            i += 1
        txr_raw_i[0] = i

    def checkpoint(upto):
        assert not bad, "；".join(bad[:5])
        for k in STRICT:
            ptr[k], ptr_a[k] = cmp(k, plan.exp[k], act[k], ptr[k], ptr_a[k], upto)
        st["rx_e"], st["rx_a"] = cmp("rx_data（rx_valid 那一拍）", plan.exp_rx, act_rx, st["rx_e"], st["rx_a"], upto)
        fold_txr()
        if not st["txr_init_ok"]:
            v0 = 0
            j = 0
            while j < len(txr_s) and txr_s[j][0] <= P.CHECK_TXREADY_FROM:
                v0 = txr_s[j][1]
                j += 1
            assert v0 == 1, (f"P-7：复位释放后（沿 {P.CHECK_TXREADY_FROM}）tx_ready 被采样为 {v0}，"
                             f"空闲且 rx_ready=1 时应为 1")
            st["txr_a"] = j
            st["txr_init_ok"] = True
        st["txr_e"], st["txr_a"] = cmp("tx_ready（沿采样值）", plan.exp_txr, txr_s, st["txr_e"], st["txr_a"], upto)

    # 检查点：第 CHECK_FIRST 帧和之后每 CHECK_EVERY 帧的 e0，最后在 end_edge
    cps = [plan.frames[i].e0 for i in range(CHECK_FIRST, len(plan.frames), CHECK_EVERY)] + [plan.end_edge]
    ci = 0
    inputs = plan.inputs
    n_in = len(inputs)
    i = 0
    while i < n_in or ci < len(cps):
        t_in = inputs[i][0] * 10 if i < n_in else None
        t_cp = cps[ci] * 10 - 3 if ci < len(cps) else None
        if t_cp is not None and (t_in is None or t_cp < t_in):
            dt = t_cp * 1000 - t_ps()
            if dt > 0:
                await Timer(dt, unit="ps")
            checkpoint(cps[ci] - 1)
            ci += 1
            continue
        dt = t_in * 1000 - t_ps()
        if dt > 0:
            await Timer(dt, unit="ps")
        v = inputs[i][0]
        while i < n_in and inputs[i][0] == v:
            _, _, kind, val = inputs[i]
            if kind == "miso":
                dut.miso.value = val
            elif kind == "cfg":
                drive_cfg(val)
            elif kind == "tx":
                dut.tx_valid.value = val[0]
                dut.tx_data.value = val[1]
            elif kind == "rx_ready":
                dut.rx_ready.value = val
            i += 1

    # 全部比完：期望表和实际表都应用完
    for k in STRICT:
        assert ptr[k] == len(plan.exp[k]) and ptr_a[k] == len(act[k]), \
            f"{k}：期望 {len(plan.exp[k])} 次变化、实际 {len(act[k])} 次，比到 {ptr[k]}/{ptr_a[k]}"
    assert st["rx_a"] == len(act_rx) == len(plan.frames), \
        f"rx_valid：实际 {len(act_rx)} 帧，应为 {len(plan.frames)}"
    METRICS["frames"] = len(plan.frames)
    METRICS["random_frames"] = plan.n_random
    METRICS["endpoint_frames"] = sum(1 for f in plan.frames if f.directed)
    METRICS["backtoback_frames"] = plan.stats["b2b"]
    METRICS["rx_blocked_starts"] = plan.stats["rx_block"]
    METRICS["cycles"] = plan.cycles
    log.info(f"PINS：{len(plan.frames)} 帧逐沿一致；{METRICS}")
