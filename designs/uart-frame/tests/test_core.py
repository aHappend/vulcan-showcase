"""u_core（uart_core）单元测试：TX_LINE、RX_LINE、RX_TOL。

按合同和 spec/architecture.md §2–§6 写，不读 RTL。参数用默认值（TX_DEPTH=1024, RX_DEPTH=1024），即顶层里的参数。
时钟 10 ns，上升沿在 10 ns 的整数倍；"沿 E" = 时刻 10·E ns 的上升沿。输入都在周期中间（≡5 mod 10 ns）驱动，
被下一个上升沿采样；rxd 在 ≡3 mod 10 ns 改变。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

from uart_ref import good_frame

TOP = "uart_core"


def now_ns():
    return int(round(get_sim_time(unit="ns")))


async def wait_until(t_ns):
    """等到绝对时刻 t_ns（必须在将来或现在）。"""
    d = t_ns - now_ns()
    assert d >= 0, f"bench: 要等到 {t_ns} ns，但现在已是 {now_ns()} ns"
    if d > 0:
        await Timer(d, unit="ns")


async def drive_for_edge(E):
    """等到沿 E 前半拍（10E-5 ns）：此时驱动的输入在沿 E 被采样。"""
    await wait_until(10 * E - 5)


def cur_edge():
    """当前时刻之后（或正在）的下一个上升沿编号。"""
    return (now_ns() + 9) // 10


async def setup(dut, div=16):
    r = now_ns() % 10                 # 上一个测试可能停在任意时刻：让上升沿落在 10 ns 的整数倍上
    if r:
        await Timer(10 - r, unit="ns")
    Clock(dut.clk, 10, unit="ns").start()
    dut.rst_n.value = 1
    dut.div.value = div
    dut.tx_push.value = 0
    dut.tx_byte.value = 0
    dut.tx_inject.value = 0
    dut.rxd.value = 1
    dut.rx_pop.value = 0
    dut.cnt_clear.value = 0
    await Timer(25, unit="ns")
    dut.rst_n.value = 0
    await Timer(60, unit="ns")
    dut.rst_n.value = 1
    await Timer(100, unit="ns")


async def reset_again(dut):
    await drive_for_edge(cur_edge() + 1)
    dut.rst_n.value = 0
    await Timer(50, unit="ns")
    dut.rst_n.value = 1
    await Timer(50, unit="ns")


class EdgeRec:
    """记录一个 1 位信号的每次变化：(时刻 ns, 新值)。只靠事件，不逐拍。"""

    def __init__(self, sig):
        self.sig = sig
        self.ev = []
        self.task = cocotb.start_soon(self._run())

    async def _run(self):
        while True:
            await self.sig.value_change
            self.ev.append((now_ns(), int(self.sig.value)))

    def take(self):
        e, self.ev = self.ev, []
        return e


# ============================================================ TX

def tx_expected(pushes, div_at):
    """spec T-2..T-5 的理想发送：pushes = [(p, byte, inj)]（按 p 排序，不会满）。
    返回 (chars, transitions)：chars = [(s, D, e, byte, inj)]，transitions = [(沿, 电平)]（只列变化）。"""
    a = -10 ** 12
    chars = []
    events = []
    for p, b, inj in pushes:
        s = max(a, p + 2)
        D = div_at(s)
        events.append((s, 0))
        for i in range(8):
            events.append((s + (1 + i) * D, (b >> i) & 1))
        events.append((s + 9 * D, 0 if inj else 1))
        if inj:
            events.append((s + 10 * D, 1))
            e = s + 11 * D
        else:
            e = s + 10 * D
        chars.append((s, D, e, b, inj))
        a = e
    trans = []
    lvl = 1
    for E, v in sorted(events, key=lambda x: x[0]):
        if v != lvl:
            trans.append((E, v))
            lvl = v
    return chars, trans


def describe_edge(E, chars):
    for j, (s, D, e, b, inj) in enumerate(chars):
        if s <= E < e + 1:
            return f"字符 {j}（字节 {b:#04x}{' 注入' if inj else ''}，D={D}）起点后 {(E - s) / D:.2f} 位"
    return "不在任何字符内"


def compare_tx(name, got, chars, trans):
    got_e = []
    for t, v in got:
        assert t % 10 == 0, f"[{name}] txd 在 {t} ns 变化，不在 clk 上升沿上（txd 应由寄存器驱动）"
        got_e.append((t // 10, v))
    n = min(len(got_e), len(trans))
    for i in range(n):
        if got_e[i] != trans[i]:
            ge, gv = got_e[i]
            we, wv = trans[i]
            raise AssertionError(
                f"[{name}] txd 第 {i} 个跳变：实际在沿 {ge} 变 {gv}，期望在沿 {we} 变 {wv}"
                f"（期望处：{describe_edge(we, chars)}；差 {ge - we} 拍）")
    assert len(got_e) == len(trans), (
        f"[{name}] txd 跳变数 {len(got_e)}，期望 {len(trans)}"
        + (f"；多出的第一个在沿 {got_e[n][0]} 变 {got_e[n][1]}（{describe_edge(got_e[n][0], chars)}）"
           if len(got_e) > n else f"；缺的第一个应在沿 {trans[n][0]} 变 {trans[n][1]}（{describe_edge(trans[n][0], chars)}）"))


async def push_seq(dut, first_edge, seq):
    """从沿 first_edge 起每拍入队一个 (byte, inj)。返回 [(p, byte, inj)]。"""
    out = []
    for k, (b, inj) in enumerate(seq):
        await drive_for_edge(first_edge + k)
        dut.tx_push.value = 1
        dut.tx_byte.value = b
        dut.tx_inject.value = inj
        out.append((first_edge + k, b, inj))
    await drive_for_edge(first_edge + len(seq))
    dut.tx_push.value = 0
    dut.tx_inject.value = 0
    return out


@cocotb.test()
async def test_tx_line(dut):
    """TX_LINE：8N1、低位先发、每位恰好 D 拍、背靠背无空闲、注入字节停止位 0 + 保护位 D 拍（T-1..T-6）。"""
    await setup(dut, 16)
    rec = EdgeRec(dut.txd)
    await Timer(1, unit="ns")
    assert int(dut.txd.value) == 1, f"复位后 txd = {int(dut.txd.value)}，期望 1（空闲高电平）"
    assert int(dut.tx_idle.value) == 1, "复位后 tx_idle 应为 1"
    rng = random.Random(0x7A11)

    async def run_case(name, D_sched, seq_groups):
        """D_sched: [(从沿 E 起, div)]；seq_groups: [(first_edge, [(b,inj)...])]。"""
        rec.take()
        sched = sorted(D_sched)

        def div_at(E):
            v = None
            for E0, d in sched:
                if E >= E0:
                    v = d
            return v

        pushes = sorted((fe + k, b, inj) for fe, seq in seq_groups for k, (b, inj) in enumerate(seq))
        actions = [(E0, "div", d) for E0, d in sched] + [(fe, "push", seq) for fe, seq in seq_groups]
        actions.sort(key=lambda x: (x[0], 0 if x[1] == "div" else 1))

        async def do_actions():
            for E0, kind, arg in actions:
                if kind == "div":
                    await drive_for_edge(E0)
                    dut.div.value = arg
                else:
                    await push_seq(dut, E0, arg)

        drv = cocotb.start_soon(do_actions())
        chars, trans = tx_expected(pushes, div_at)
        end_e = chars[-1][2]
        # 发送中途：tx_idle 应为 0
        mid = chars[0][0] + 3
        await drive_for_edge(mid)
        await ReadOnly()
        assert int(dut.tx_idle.value) == 0, f"[{name}] 第一个字符发送中（沿 {mid} 前一拍）tx_idle=1，期望 0"
        await Timer(1, unit="ns")
        await drv
        await wait_until(10 * end_e + 2 * 10 * 16 + 5)
        got = rec.take()
        compare_tx(name, got, chars, trans)
        await ReadOnly()
        assert int(dut.txd.value) == 1, f"[{name}] 发完后 txd={int(dut.txd.value)}，期望 1"
        assert int(dut.tx_idle.value) == 1, f"[{name}] 发完后（沿 {end_e} 之后 32 拍）tx_idle=0，期望 1"
        assert int(dut.tx_level.value) == 0, f"[{name}] 发完后 tx_level={int(dut.tx_level.value)}，期望 0"
        await Timer(5, unit="ns")
        dut._log.info(f"[{name}] {len(chars)} 个字符、{len(trans)} 个跳变全对")

    # A. D=16，16 个字节背靠背入队：字符之间不留空闲
    E0 = cur_edge() + 2
    seq = [(b, 0) for b in [0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80, 0x7E, 0x0F]] + [(rng.randrange(256), 0) for _ in range(8)]
    await run_case("A D=16 背靠背", [(E0 - 1, 16)], [(E0, seq)])

    # B. 注入字节：停止位 0，之后恰好 D 拍空闲，再接下一个
    E0 = cur_edge() + 2
    seq = [(0x7E, 0), (0x41, 1), (0x42, 0), (0x00, 1), (0xFF, 1), (0x5A, 0), (0x80, 1)]
    await run_case("B D=16 注入", [(E0 - 1, 16)], [(E0, seq)])

    # C. 奇数 D=17、D=100、D=868
    for D, n in ((17, 4), (100, 3), (868, 2)):
        E0 = cur_edge() + 2
        seq = [(0x55, 0)] + [(rng.randrange(256), rng.random() < 0.3) for _ in range(n - 1)]
        seq = [(b, int(i)) for b, i in seq]
        await run_case(f"C D={D}", [(E0 - 1, D)], [(E0, seq)])

    # D. 入队时刻的边界（T-5）：e−2 入队紧接着发，e−1 入队空 1 拍，空闲后入队 s = p+2
    E0 = cur_edge() + 2
    e0 = E0 + 2 + 160
    e1 = e0 + 160
    e2 = e1 + 1 + 160
    await run_case("D 入队边界", [(E0 - 1, 16)],
                   [(E0, [(0x3C, 0)]), (e0 - 2, [(0xC3, 0)]), (e1 - 1, [(0x99, 0)]), (e2 + 37, [(0x66, 0)])])
    # 注入字节的结束沿 e = s+11D 处同样的边界
    E0 = cur_edge() + 2
    e0 = E0 + 2 + 11 * 16
    await run_case("D' 注入后入队边界", [(E0 - 1, 16)], [(E0, [(0x81, 1)]), (e0 - 2, [(0x18, 0)])])

    # E. 字符中途改 div：正在发的不变，下一个字符按起点沿采样到的值
    E0 = cur_edge() + 2
    s0 = E0 + 2
    await run_case("E 中途改 div", [(E0 - 1, 16), (s0 + 5 * 16, 32), (s0 + 160 + 3 * 32 + 7, 20)],
                   [(E0, [(0x55, 0), (0xA5, 0), (0x55, 0)])])

    # F. D=65535：两个字节（每位 65535 拍）
    E0 = cur_edge() + 2
    await run_case("F D=65535", [(E0 - 1, 65535)], [(E0, [(0x55, 0), (0xB4, 0)])])
    rec.task.cancel()


# ============================================================ RX

class RxMon:
    """记录每次 rx_valid 脉冲：(上升时刻 ns, rx_byte, rx_stop_ok, 脉冲宽度 ns)。"""

    def __init__(self, dut):
        self.dut = dut
        self.got = []
        self.task = cocotb.start_soon(self._run())

    async def _run(self):
        d = self.dut
        while True:
            await RisingEdge(d.rx_valid)
            t = now_ns()
            await ReadOnly()
            b = int(d.rx_byte.value)
            ok = int(d.rx_stop_ok.value)
            await FallingEdge(d.rx_valid)
            self.got.append((t, b, ok, now_ns() - t))

    def take(self):
        g, self.got = self.got, []
        return g


def char_levels(b, stop=1):
    return [0] + [(b >> i) & 1 for i in range(8)] + [stop]


class LineDriver:
    """按绝对时刻排好的 (t_ns, 电平) 驱动 rxd。"""

    def __init__(self, dut):
        self.dut = dut

    async def play(self, events):
        for t, v in sorted(events, key=lambda x: x[0]):   # 稳定排序：同一时刻按列出的先后，后列的生效
            await wait_until(t)
            self.dut.rxd.value = v


def ideal_char_events(T, D, b, stop=1, tail_low=0):
    """起点 T ns（≡3 mod 10）的理想字符：每位 10·D ns。tail_low：停止位后再低 tail_low 拍（帧错后的断线）。"""
    ev = []
    for k, v in enumerate(char_levels(b, stop)):
        ev.append((T + 10 * k * D, v))
    end = T + 10 * 10 * D
    if stop == 0 and tail_low:
        end += 10 * tail_low
    ev.append((end, 1))
    return ev, end


def expected_delivery_ns(T, D):
    """spec R-2/R-3/R-5：f = T 之后的第一个沿；g = f + H + 9D；rx_valid 在沿 g+2 升起。"""
    f = (T + 9) // 10
    g = f + D // 2 + 9 * D
    return 10 * (g + 2)


def next_T(t):
    """t 之后第一个 ≡3 mod 10 的时刻。"""
    return t + ((3 - t) % 10)


async def pop_all(dut, n_max=2000):
    """逐拍弹出接收缓冲（B-3：rx_head 在周期 (q−1,q) 给出被弹出的字节）。返回 [{ferr,byte}]。"""
    out = []
    for _ in range(n_max + 1):
        await drive_for_edge(cur_edge() + 1)
        dut.rx_pop.value = 1
        await ReadOnly()
        lvl = int(dut.rx_level.value)
        if lvl == 0:
            break
        out.append(int(dut.rx_head.value) & 0x1FF)
        await Timer(1, unit="ns")
    await Timer(1, unit="ns")
    await drive_for_edge(cur_edge() + 1)
    dut.rx_pop.value = 0
    await Timer(10, unit="ns")
    return out


def check_deliveries(name, got, want):
    """want: [(t_ns 或 None, byte, stop_ok)]。"""
    for i in range(min(len(got), len(want))):
        t, b, ok, w = got[i]
        wt, wb, wok = want[i]
        assert w == 10, f"[{name}] 第 {i} 个 rx_valid 脉冲宽 {w} ns，期望 10 ns（一拍）"
        assert b == wb and ok == wok, (
            f"[{name}] 第 {i} 个字符：收到字节 {b:#04x} stop_ok={ok}，期望 {wb:#04x} stop_ok={wok}（{t} ns 交付）")
        if wt is not None:
            assert t == wt, (f"[{name}] 第 {i} 个字符（{wb:#04x}）在 {t} ns 交付，期望 {wt} ns"
                             f"（spec R-5：沿 g+2，g=f+H+9D；差 {(t - wt) // 10} 拍）")
    assert len(got) == len(want), (
        f"[{name}] 交付了 {len(got)} 个字符，期望 {len(want)} 个"
        + (f"；多出的第一个：{got[len(want)][1]:#04x} stop_ok={got[len(want)][2]} 在 {got[len(want)][0]} ns"
           if len(got) > len(want) else f"；缺的第一个：{want[len(got)][1]:#04x}"))


@cocotb.test()
async def test_rx_line(dut):
    """RX_LINE：8N1 接收，在每位中间采样，交付字节和停止位，帧错后先等线变高，字节进缓冲、给解析器。"""
    await setup(dut, 16)
    mon = RxMon(dut)
    line = LineDriver(dut)
    rng = random.Random(0x5E11)
    all_want = []          # 全部交付，用于缓冲核对
    ferr_n = 0

    # 1. 理想波形，D=16 和 D=100、D=17（奇数），背靠背
    for D, data in ((16, [0x00, 0xFF, 0x55, 0xAA, 0x7E, 0x01, 0x80] + [rng.randrange(256) for _ in range(6)]),
                    (17, [0x3C, 0xC3, rng.randrange(256)]),
                    (100, [0x5A, 0xA5, rng.randrange(256)])):
        dut.div.value = D
        await Timer(20, unit="ns")
        T = next_T(now_ns() + 50)
        ev, want = [], []
        for b in data:
            e, end = ideal_char_events(T, D, b)
            ev += e
            want.append((expected_delivery_ns(T, D), b, 1))
            T = end
        await line.play(ev)
        # 中途查 rx_idle 在字符里为 0 已由下面的单独检查覆盖；等最后一个交付
        await wait_until(want[-1][0] + 10 * 3 * D)
        check_deliveries(f"理想 D={D}", mon.take(), want)
        all_want += want

    # 2. 只在每位中点附近给出真值，其余时间给相反电平：采样点偏离中点 ±w 拍就会错
    for D, w in ((16, 3), (100, 10), (868, 60)):
        dut.div.value = D
        await Timer(20, unit="ns")
        H = D // 2
        data = [0x55, 0xAA, 0x0F, rng.randrange(256)]
        T = next_T(now_ns() + 50)
        ev, want = [], []
        for b in data:
            f = (T + 9) // 10
            lv = char_levels(b, 1)
            ev.append((T, 0))
            for k in range(10):
                S = f + H + k * D
                # 真值在沿 S−w+1 .. S+w−1 被采样
                if k > 0:
                    ev.append((10 * (S - w) + 3, lv[k]))
                if k < 9:
                    ev.append((10 * (S + w - 1) + 3, 1 - lv[k + 1]))
            want.append((expected_delivery_ns(T, D), b, 1))
            T = next_T(10 * (f + H + 9 * D + w + 2))
        ev.append((T, 1))
        await line.play(ev)
        await wait_until(want[-1][0] + 10 * 3 * D)
        check_deliveries(f"中点窗口 D={D} ±{w}", mon.take(), want)
        all_want += want

    # 3. 假起始（R-4）：低电平短于 H，丢弃；接着的正常字符照收
    D = 16
    dut.div.value = D
    await Timer(20, unit="ns")
    T = next_T(now_ns() + 50)
    ev = [(T, 0), (T + 10 * (D // 2 - 2), 1)]            # 6 拍低
    T2 = next_T(T + 10 * 3 * D)
    ev += [(T2, 0), (T2 + 10, 1)]                          # 1 拍低
    T3 = next_T(T2 + 10 * 3 * D)
    e, end = ideal_char_events(T3, D, 0x96)
    ev += e
    await line.play(ev)
    await wait_until(expected_delivery_ns(T3, D) + 10 * 3 * D)
    want = [(expected_delivery_ns(T3, D), 0x96, 1)]
    check_deliveries("假起始", mon.take(), want)
    all_want += want

    # 4. 帧错：停止位 0 后线再低 2D 拍（断线），之后高 D 拍、正常字符：只交付两个字符
    for D in (16, 100):
        dut.div.value = D
        await Timer(20, unit="ns")
        T = next_T(now_ns() + 50)
        e1, end1 = ideal_char_events(T, D, 0x3C, stop=0, tail_low=2 * D)
        T2 = next_T(end1 + 10 * D)
        e2, end2 = ideal_char_events(T2, D, 0x5A)
        # 帧错后线只高 3 拍，就来下一个起始位（"看到一次 1 就够"）
        T3 = next_T(end2 + 10 * 2 * D)
        e3, end3 = ideal_char_events(T3, D, 0xE7, stop=0)
        T4 = next_T(end3 + 30)
        e4, end4 = ideal_char_events(T4, D, 0x24)
        await line.play(e1 + e2 + e3 + e4)
        await wait_until(expected_delivery_ns(T4, D) + 10 * 3 * D)
        want = [(expected_delivery_ns(T, D), 0x3C, 0), (expected_delivery_ns(T2, D), 0x5A, 1),
                (expected_delivery_ns(T3, D), 0xE7, 0), (expected_delivery_ns(T4, D), 0x24, 1)]
        check_deliveries(f"帧错 D={D}", mon.take(), want)
        all_want += want
        ferr_n += 2

    # 5. rx_idle：字符中为 0，结束后为 1
    D = 16
    dut.div.value = D
    await Timer(20, unit="ns")
    T = next_T(now_ns() + 50)
    e, end = ideal_char_events(T, D, 0x11)
    play = cocotb.start_soon(line.play(e))
    await wait_until(T + 10 * 5 * D)
    await ReadOnly()
    assert int(dut.rx_idle.value) == 0, f"字符接收中（起点后 5 位）rx_idle=1，期望 0"
    await play
    await wait_until(expected_delivery_ns(T, D) + 10 * 3 * D)
    await ReadOnly()
    assert int(dut.rx_idle.value) == 1, "字符收完后 rx_idle=0，期望 1"
    await Timer(1, unit="ns")
    want = [(expected_delivery_ns(T, D), 0x11, 1)]
    check_deliveries("rx_idle", mon.take(), want)
    all_want += want

    # 6. 交给接收缓冲：按到达顺序 {ferr, byte}
    assert int(dut.cnt_ferr.value) == ferr_n, f"cnt_ferr={int(dut.cnt_ferr.value)}，期望 {ferr_n}（收到 {ferr_n} 个停止位为 0 的字符）"
    lvl = int(dut.rx_level.value)
    assert lvl == len(all_want), f"rx_level={lvl}，期望 {len(all_want)}（收到的字符数）"
    buf = await pop_all(dut)
    exp = [((1 - ok) << 8) | b for _, b, ok in all_want]
    for i, (g, w) in enumerate(zip(buf, exp)):
        assert g == w, f"接收缓冲第 {i} 个：{g:#05x}，期望 {w:#05x}（{{ferr,byte}}）"
    assert len(buf) == len(exp), f"从接收缓冲弹出 {len(buf)} 个，期望 {len(exp)} 个"

    # 7. 交给帧解析器：经 rxd 收一帧好帧、一帧 CRC 错帧
    g0, b0 = int(dut.cnt_good.value), int(dut.cnt_bad.value)
    fr = good_frame([0x31, 0x32, 0x33])
    bad = list(fr)
    bad[-1] ^= 0x40
    T = next_T(now_ns() + 50)
    ev = []
    last = T
    for b in fr + bad:
        e, end = ideal_char_events(T, D, b)
        ev += e
        last = T
        T = end
    await line.play(ev)
    await wait_until(expected_delivery_ns(last, D) + 10 * 3 * D)
    got = mon.take()
    assert len(got) == len(fr) + len(bad), f"收帧：交付 {len(got)} 个字符，期望 {len(fr) + len(bad)}"
    dg, db = int(dut.cnt_good.value) - g0, int(dut.cnt_bad.value) - b0
    assert (dg, db) == (1, 1), f"经 rxd 收一好帧一坏帧后 cnt_good 增 {dg}、cnt_bad 增 {db}，期望 1、1"
    mon.task.cancel()


@cocotb.test()
async def test_rx_tol(dut):
    """RX_TOL：发送方位长偏 ε ∈ {0, ±1%, ±2%}，D ∈ {16,100,868,65535}，背靠背，逐字节收对、不报帧错（spec R-TOL）。"""
    await setup(dut, 16)
    mon = RxMon(dut)
    line = LineDriver(dut)
    rng = random.Random(0x701)
    total = 0
    for D, n in ((16, 30), (100, 12), (868, 5), (65535, 2)):
        for eps in (0.0, 0.01, -0.01, 0.02, -0.02):
            name = f"D={D} ε={eps:+.0%}"
            await reset_again(dut)
            dut.div.value = D
            await Timer(30, unit="ns")
            data = [0x55, 0xAA, 0x00, 0xFF, 0x0F, 0xF0][:n] + [rng.randrange(256) for _ in range(max(0, n - 6))]
            data = data[:n]
            T0 = next_T(now_ns() + 50)
            bit_ns = 10.0 * D * (1 + eps)
            ev = []
            for j, b in enumerate(data):
                for k, v in enumerate(char_levels(b, 1)):
                    t = T0 + int(round((10 * j + k) * bit_ns))
                    if t % 10 == 0:
                        t += 1                     # 不和 clk 上升沿同时
                    ev.append((t, v))
            t_end = T0 + int(round(10 * len(data) * bit_ns))
            await line.play(ev)
            await wait_until(t_end + 10 * 2 * D)
            got = mon.take()
            for i in range(min(len(got), len(data))):
                assert got[i][1] == data[i] and got[i][2] == 1, (
                    f"[{name}] 第 {i} 个字符收到 {got[i][1]:#04x} stop_ok={got[i][2]}，期望 {data[i]:#04x} stop_ok=1")
            assert len(got) == len(data), f"[{name}] 收到 {len(got)} 个字符，期望 {len(data)} 个"
            cf = int(dut.cnt_ferr.value)
            assert cf == 0, f"[{name}] cnt_ferr={cf}，期望 0（不报帧错）"
            lvl = int(dut.rx_level.value)
            assert lvl == len(data), f"[{name}] rx_level={lvl}，期望 {len(data)}"
            total += len(data)
            dut._log.info(f"[{name}] {len(data)} 个字符全对")
    assert total == 5 * (30 + 12 + 5 + 2)
    mon.task.cancel()
