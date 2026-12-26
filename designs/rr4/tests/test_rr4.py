"""rr4 的 cocotb 测试（Verifier，依据合同 v1 与 spec/architecture.md 第 3、4、5.3 节）。

SIM_MODEL：test_sim_model 逐拍把 grant 和轮询参考模型比对，同时逐拍检查
MUTEX、GRANT_REQ、NO_IDLE、FAIR（5.1 的滑动窗口计数）、RESET_START（5.2）
以及 "rst=1 的拍 grant=0"。只通过端口驱动和读数。

拍的约定（spec 第 3 节）：在 RisingEdge(clk) 之后写 req/rst，在 FallingEdge(clk)
（这一拍的稳定点）读 grant；参考模型在随后的上升沿推进。每拍工作量固定，
没有等待输出的循环，所以在空设计上也按时结束。
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

TOP = "rr4"
METRICS = {}

RANDOM_SEED = 20261225


class RR4Model:
    """spec 第 4 节的参考模型：2 位指针 p。"""

    def __init__(self):
        self.p = None  # 第一次复位之前未知

    def grant(self, req, rst):
        if rst or req == 0:
            return 0
        for d in range(4):
            k = (self.p + d) % 4
            if (req >> k) & 1:
                return 1 << k
        raise AssertionError("unreachable")

    def step(self, req, rst, grant):
        if rst:
            self.p = 0
        elif grant != 0:
            k = grant.bit_length() - 1
            self.p = (k + 1) % 4


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.model = RR4Model()
        self.cycle = 0
        self.w = [0, 0, 0, 0]       # spec 5.1：连续请求且未授权的拍数
        self.first = True           # spec 5.2：复位后还没有过 req!=0 的非复位拍
        self.valid = False          # 已经经过第一次复位
        self.phase = "init"
        # 激励覆盖的计数（结束时检查每一类都发生过，防止激励退化）
        self.hits = {
            "grant": [0, 0, 0, 0],
            "tight": [0, 0, 0, 0],      # w[i]==3 且第 4 拍拿到（紧上界）
            "first_arb_multi": 0,       # 首次仲裁且 req 多位
            "rst_with_p_nonzero": 0,    # 指针不为 0 时复位
            "rst_with_req": 0,          # 复位拍 req 不为 0
            "idle": 0,                  # 非复位拍 req=0
            "withdraw_waiting": 0,      # 等待中撤销请求
        }

    def _ctx(self, req, rst, g):
        return (f"[{self.phase}] cycle {self.cycle}: rst={rst} req={req:04b} "
                f"grant={g:04b} model_p={self.model.p} w={self.w} first={int(self.first)}")

    async def tick(self, req, rst=0):
        """一拍：上升沿后驱动，下降沿读 grant 并检查，然后推进参考模型。"""
        dut = self.dut
        await RisingEdge(dut.clk)
        dut.req.value = req
        dut.rst.value = rst
        await FallingEdge(dut.clk)
        gv = dut.grant.value
        assert gv.is_resolvable, f"{self._ctx(req, rst, 0)}: grant 不可解析（X/Z）：{gv}"
        g = int(gv)
        ctx = self._ctx(req, rst, g)

        if self.valid:
            # rst=1 的拍 grant=0
            if rst:
                assert g == 0, f"{ctx}: 复位拍 grant 应为 0000，实际 {g:04b}"
            # MUTEX
            assert (g & (g - 1)) == 0, f"{ctx}: MUTEX 违反，grant 多于一位为 1"
            # GRANT_REQ
            assert (g & ~req & 0xF) == 0, f"{ctx}: GRANT_REQ 违反，grant & ~req = {g & ~req & 0xF:04b}，应为 0000"
            # NO_IDLE
            if not rst and req != 0:
                assert g != 0, f"{ctx}: NO_IDLE 违反，非复位拍 req!=0 但 grant=0000"
            # FAIR：仍在请求且已等满 3 拍，第 4 拍必须授权
            if not rst:
                for i in range(4):
                    if (req >> i) & 1 and self.w[i] >= 3:
                        assert (g >> i) & 1, (f"{ctx}: FAIR 违反，请求者 {i} 已连续请求 {self.w[i]} 拍未授权，"
                                              f"第 {self.w[i] + 1} 拍仍无 grant[{i}]")
            # RESET_START
            if not rst and self.first and req != 0:
                low = req & -req
                assert g == low, (f"{ctx}: RESET_START 违反，复位后首次仲裁应给最低位 {low:04b}，"
                                  f"实际 {g:04b}")
            # 参考模型逐拍比对
            want = self.model.grant(req, rst)
            assert g == want, f"{ctx}: 与参考模型不一致，期望 grant={want:04b}，实际 {g:04b}"

            # 覆盖计数
            if not rst:
                if g:
                    k = g.bit_length() - 1
                    self.hits["grant"][k] += 1
                    if self.w[k] == 3:
                        self.hits["tight"][k] += 1
                if req == 0:
                    self.hits["idle"] += 1
                if self.first and req != 0 and (req & (req - 1)):
                    self.hits["first_arb_multi"] += 1
            else:
                if self.model.p not in (None, 0):
                    self.hits["rst_with_p_nonzero"] += 1
                if req:
                    self.hits["rst_with_req"] += 1

        # 推进端口级辅助状态（下一个上升沿）
        if self.valid or rst:
            if rst:
                self.w = [0, 0, 0, 0]
                self.first = True
            else:
                for i in range(4):
                    if (req >> i) & 1 and not (g >> i) & 1:
                        self.w[i] += 1
                    else:
                        if self.w[i] > 0 and not (req >> i) & 1:
                            self.hits["withdraw_waiting"] += 1
                        self.w[i] = 0
                if req != 0:
                    self.first = False
            self.model.step(req, rst, g)
            if rst:
                self.valid = True
        self.cycle += 1
        return g

    async def reset(self, n=2, req=0):
        for _ in range(n):
            await self.tick(req, rst=1)

    async def set_pointer(self, p):
        """复位后把指针推到 p：p=0 时什么都不做；否则只让 p-1 请求一拍。"""
        await self.reset(1)
        if p != 0:
            await self.tick(1 << (p - 1))
        assert self.model.p == p


@cocotb.test()
async def test_sim_model(dut):
    """SIM_MODEL：定向用例、穷举（指针 x req）、随机序列和中途复位，逐拍比对参考模型并检查五条性质。"""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value = 0
    dut.req.value = 0
    b = Bench(dut)

    # 先撤销复位一拍，再复位（不校验第一次复位之前的拍）
    b.phase = "pre-reset"
    await b.tick(0, rst=0)
    b.phase = "reset"
    await b.reset(2, req=0xF)

    # ---- 1. 单路：每一路单独长时间请求，每拍都拿到 ----
    b.phase = "single"
    for i in range(4):
        for _ in range(8):
            g = await b.tick(1 << i)
            assert g == 1 << i, f"[single] cycle {b.cycle - 1}: 只有 {i} 请求，应每拍授权给它，实际 {g:04b}"

    # ---- 2. 四路全请求：0,1,2,3,0,...（从复位后的指针 0 开始） ----
    b.phase = "all"
    await b.reset(1)
    for n in range(12):
        g = await b.tick(0xF)
        assert g == 1 << (n % 4), f"[all] 第 {n} 拍应授权 {n % 4}，实际 {g:04b}"

    # ---- 3. 公平性最坏情况：指针在 i+1 时四路都请求，i 在第 4 拍才拿到 ----
    b.phase = "fair-worst"
    for i in range(4):
        await b.set_pointer(i)          # i 请求那一拍不在这里：先把指针推到 i
        await b.tick(1 << i)            # i 拿到一次，指针变成 i+1；i 继续请求
        seen = []
        for n in range(4):
            seen.append(await b.tick(0xF))
        assert seen[3] == 1 << i and all(not (s >> i) & 1 for s in seen[:3]), (
            f"[fair-worst] i={i}：四路全请求的 4 拍应在第 4 拍才授权 {i}，实际 {[f'{s:04b}' for s in seen]}")

    # ---- 4. 请求中途撤销 ----
    b.phase = "withdraw-granted"
    await b.reset(1)
    for _ in range(8):
        g = await b.tick(0xF)
        await b.tick(0xF & ~g)          # 被授权者下一拍撤销
    b.phase = "withdraw-waiting"
    for i in range(4):
        await b.set_pointer((i + 1) % 4)
        await b.tick(0xF)               # i 排在最后
        await b.tick(0xF)
        await b.tick(0xF & ~(1 << i))   # i 在排队时撤销
        await b.tick(0xF)               # 再请求：重新计数
        await b.tick(0xF)
        await b.tick(0xF)
        await b.tick(0xF)

    # ---- 5. 没有请求的拍：指针保持不变 ----
    b.phase = "idle"
    for p in range(4):
        await b.set_pointer(p)
        for _ in range(3):
            await b.tick(0)
        g = await b.tick(0xF)
        assert g == 1 << p, f"[idle] 指针 {p} 后空闲 3 拍，req=1111 应授权 {p}，实际 {g:04b}"

    # ---- 6. 穷举：每个指针 x 每个 req（含 0）----
    b.phase = "exhaustive"
    for p in range(4):
        for r in range(16):
            await b.set_pointer(p)
            await b.tick(r)

    # ---- 7. 运行中途复位 ----
    b.phase = "mid-reset"
    for p in (1, 2, 3):
        for n_rst in (1, 2):
            for rr in (0xF, 0xC, 0xA, 0x8):
                await b.set_pointer(p)                 # 指针为 p（1..3）
                assert b.model.p == p
                await b.reset(n_rst, req=rr)           # 复位拍带请求：grant 必须为 0
                await b.tick(0)                        # 复位后先空闲一拍：first 仍为 1
                g = await b.tick(rr)
                low = rr & -rr
                assert g == low, f"[mid-reset] 复位后首次仲裁 req={rr:04b} 应授权 {low:04b}，实际 {g:04b}"

    # ---- 8. 随机序列（带种子），含随机中途复位 ----
    b.phase = "random"
    rng = random.Random(RANDOM_SEED)
    req = 0
    for n in range(6000):
        mode = (n // 500) % 3
        if mode == 0:
            req = rng.randrange(16)                     # 每拍独立
        elif mode == 1:
            for i in range(4):                          # 粘滞：每位以 0.1 翻转，形成长时间保持
                if rng.random() < 0.1:
                    req ^= 1 << i
        else:
            req = rng.choice([0xF, 0xE, 0xD, 0xB, 0x7, 0xF, 0xF, rng.randrange(16)])
        rst = 1 if rng.random() < 0.01 else 0
        await b.tick(req, rst)
        if rst and rng.random() < 0.5:
            await b.tick(req, 1)

    # ---- 激励覆盖检查 ----
    h = b.hits
    dut._log.info(f"cycles={b.cycle} hits={h}")
    assert all(x > 0 for x in h["grant"]), f"激励覆盖不足：各路授权次数 {h['grant']}"
    assert all(x > 0 for x in h["tight"]), f"激励覆盖不足：各路第 4 拍才授权（紧上界）的次数 {h['tight']}"
    for k in ("first_arb_multi", "rst_with_p_nonzero", "rst_with_req", "idle", "withdraw_waiting"):
        assert h[k] > 0, f"激励覆盖不足：{k} = {h[k]}"
    METRICS["sim_cycles"] = b.cycle
