"""aes128_enc 的逐拍总线台架和按 spec/architecture.md R-1..R-8 写的寄存器模型。只通过端口驱动和观察。

时序约定（spec §4 “沿 e 采样到”）：台架在上升沿 e 之后驱动输入（它们在沿 e+1 被采样），在下降沿读输出
（即沿 e+1 将采样到的值）。所以 tick() 的“沿号” e+1 同时是：本拍驱动的读/写被采样的沿，和本拍观察到的
reg_rvalid/reg_rdata 被采样的沿。沿 t 采样到的读在沿 t+k 采样到 rvalid=1 时，读延迟记为 k（spec R-2 要求 1）。

读按发出顺序与 reg_rvalid 配对，不假定延迟：没有未应答的读时 rvalid=1 是杂散应答（判失败），一次读 1023 拍
没有应答判失败（板子的读超时）。所以全 0 / 全 1 的 null 设计很快失败。
"""
from collections import deque

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

from aes_ref import M64, aes128, join, split

ID_VALUE = 0x4145533132380001
A_ID, A_STATUS, A_KEY0, A_KEY1, A_PT0, A_PT1, A_CT0, A_CT1, A_BLOCKS, A_DROPPED = range(10)
NAMES = {0: "ID", 1: "STATUS", 2: "KEY0", 3: "KEY1", 4: "PT0", 5: "PT1", 6: "CT0", 7: "CT1",
         8: "BLOCKS", 9: "DROPPED"}
ADDR_BITS = 18
READ_TIMEOUT = 1023   # 板子的读超时（拍）
L_MAX = 16            # spec R-1：块延迟 L 的上限
L_MIN = 4


def rname(a):
    return NAMES.get(a, f"未定义地址 0x{a:05x}")


class Read:
    __slots__ = ("edge", "addr", "expect", "data", "lat", "note")

    def __init__(self, edge, addr, expect, note):
        self.edge, self.addr, self.expect, self.note = edge, addr, expect, note
        self.data = None
        self.lat = None


class Model:
    """spec R-1..R-8 的逐沿模型。step(e, ...) 处理沿 e：先取读快照（R-3），再执行写（R-4/R-6），再完成（R-5）。

    块在沿 t 启动，在沿 t+L-1 更新完成状态（于是沿 t+L 发起的读读到 DONE=1，沿 t+1..t+L-1 读到 BUSY=1、DONE=0）。
    """

    def __init__(self, L):
        self.L = L
        self.reset()

    def reset(self):
        self.key0 = self.key1 = self.pt0 = self.pt1 = 0
        self.ct0 = self.ct1 = 0
        self.done = self.busy = 0
        self.blocks = self.dropped = 0
        self.inflight = None      # (启动沿, key, pt)
        self.last_start = None
        self.total = getattr(self, "total", 0)   # 不随复位清零：台架自检用

    def value(self, a):
        if a == A_ID:
            return ID_VALUE
        if a == A_STATUS:
            return self.done | (self.busy << 1)
        if a in (A_KEY0, A_KEY1):
            return 0
        return {A_PT0: self.pt0, A_PT1: self.pt1, A_CT0: self.ct0, A_CT1: self.ct1,
                A_BLOCKS: self.blocks, A_DROPPED: self.dropped}.get(a, 0)

    def state(self):
        s = f"模型状态：DONE={self.done} BUSY={self.busy} BLOCKS={self.blocks} DROPPED={self.dropped}"
        if self.inflight:
            s += f"，进行中的块在沿 {self.inflight[0]} 启动、应在沿 {self.inflight[0] + self.L - 1} 完成（L={self.L}）"
        elif self.last_start is not None:
            s += f"，上一块在沿 {self.last_start} 启动（L={self.L}）"
        return s

    def step(self, e, rst, read, write, wdata):
        if rst:
            self.reset()
            return None
        exp = self.value(read) if read is not None else None
        fin = self.inflight
        busy_before = self.busy
        if write is not None:
            if write == A_KEY0:
                self.key0 = wdata
            elif write == A_KEY1:
                self.key1 = wdata
            elif write == A_PT0:
                self.pt0 = wdata
            elif write == A_PT1:
                self.pt1 = wdata
                if busy_before:
                    self.dropped = (self.dropped + 1) & M64
                else:
                    self.inflight = (e, join(self.key0, self.key1), join(self.pt0, self.pt1))
                    self.last_start = e
                    self.done, self.busy = 0, 1
        if fin is not None and e == fin[0] + self.L - 1:
            self.ct0, self.ct1 = split(aes128(fin[1], fin[2]))
            self.done, self.busy = 1, 0
            self.blocks = (self.blocks + 1) & M64
            self.total += 1
            self.inflight = None
        return exp


class Bus:
    def __init__(self, dut, period_ns=10):
        self.dut = dut
        self.period = period_ns
        self.e = 0
        self.pending = deque()
        self.lats = []
        self.model = None
        self.answered = 0
        self.cur = {}
        self.h = {n: getattr(dut, n) for n in
                  ("clk", "rst_n", "reg_read", "reg_write", "reg_addr", "reg_wdata", "reg_rdata", "reg_rvalid")}

    def _set(self, name, v):
        if self.cur.get(name) != v:
            self.h[name].value = v
            self.cur[name] = v

    async def start(self, reset_cycles=4):
        """时钟起振，rst_n 先为 1，再拉低 reset_cycles 拍复位（知识库：从未复位到复位，让复位沿可见）。"""
        for n, v in (("rst_n", 1), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
            self.h[n].value = v
            self.cur[n] = v
        Clock(self.h["clk"], self.period, unit="ns").start()
        await RisingEdge(self.h["clk"])
        await RisingEdge(self.h["clk"])
        await self.reset(reset_cycles)

    async def tick(self, read=None, write=None, wdata=0, rst=False, note=""):
        """一拍：驱动在沿 e=self.e+1 被采样的输入，观察沿 e 采样到的输出，再过沿 e。返回本拍发出的读（或 None）。

        read 与 write 同时给出时两者必须是同一地址（同拍读写，R-3）。rst=True：rst_n 在沿 e 采样为 0。
        """
        e = self.e + 1
        addr = read if read is not None else (write if write is not None else self.cur.get("reg_addr", 0))
        if read is not None and write is not None:
            assert read == write, "台架错误：同拍读写必须同一地址"
        self._set("rst_n", 0 if rst else 1)
        self._set("reg_read", 1 if read is not None else 0)
        self._set("reg_write", 1 if write is not None else 0)
        self._set("reg_addr", addr)
        if write is not None:
            self._set("reg_wdata", wdata & M64)
        exp = None
        if self.model is not None:
            exp = self.model.step(e, rst, read, write, wdata & M64)
        r = None
        if read is not None and not rst:
            r = Read(e, read, exp, note)
            self.pending.append(r)
        await FallingEdge(self.h["clk"])
        rvh = self.h["reg_rvalid"].value
        assert rvh.is_resolvable, f"沿 {e}: reg_rvalid 不是 0/1（{rvh}）"
        rv = int(rvh)
        if rst:
            assert rv == 0, (f"沿 {e}: rst_n 采样为 0，但 reg_rvalid 采样为 1（R-7：复位沿上的 rvalid 必须为 0，"
                             f"在途的读不应答）；在途的读：{[(p.edge, rname(p.addr)) for p in self.pending]}")
            self.pending.clear()
        elif rv:
            assert self.pending, (f"沿 {e}: reg_rvalid=1，但没有未应答的读（杂散应答，或 rvalid 不止一拍）")
            p = self.pending.popleft()
            dh = self.h["reg_rdata"].value
            assert dh.is_resolvable, f"沿 {e}: reg_rdata 含 X/Z，应答的是沿 {p.edge} 读 {rname(p.addr)}"
            p.data = int(dh)
            p.lat = e - p.edge
            self.lats.append(p.lat)
            self.answered += 1
            if p.expect is not None and p.data != p.expect:
                raise AssertionError(
                    f"沿 {p.edge} 读 {rname(p.addr)}（{p.note}）：读到 0x{p.data:016x}，按 spec 应为 0x{p.expect:016x}"
                    f"（应答在沿 {e}）；{self.model.state()}")
        if self.pending:
            assert e - self.pending[0].edge < READ_TIMEOUT, (
                f"沿 {self.pending[0].edge} 读 {rname(self.pending[0].addr)}（{self.pending[0].note}）"
                f"在 {READ_TIMEOUT} 拍内没有 reg_rvalid 应答")
        await RisingEdge(self.h["clk"])
        self.e = e
        return r

    async def write(self, addr, data, note=""):
        await self.tick(write=addr, wdata=data, note=note)

    async def read(self, addr, note=""):
        """发出一次读并等到它的应答，返回读数。"""
        r = await self.tick(read=addr, note=note)
        while r.data is None:
            await self.tick()
        return r.data

    async def idle(self, n=1):
        for _ in range(n):
            await self.tick()

    async def drain(self):
        while self.pending:
            await self.tick()

    async def reset(self, cycles=3, read=None, write=None, wdata=0):
        for _ in range(cycles):
            await self.tick(rst=True, read=read, write=write, wdata=wdata)
        self.pending.clear()


async def write_key(bus, key):
    k0, k1 = split(key)
    await bus.write(A_KEY0, k0)
    await bus.write(A_KEY1, k1)


async def start_block(bus, pt, key=None):
    """（可选写密钥）写 PT0，再写 PT1；返回写 PT1 的沿 t。"""
    if key is not None:
        await write_key(bus, key)
    p0, p1 = split(pt)
    await bus.write(A_PT0, p0)
    t = bus.e + 1
    await bus.write(A_PT1, p1)
    return t


async def poll_done(bus, t, tag=""):
    """从沿 t+1 起每拍发一次 STATUS 读，直到某个应答显示 DONE=1（那一拍之后不再发）。最多发 L_MAX 次。

    返回 (显示 DONE 的那次读的沿 - t, 本次轮询的读)。读的应答按配对得到，不假定读延迟。
    """
    polls = []
    while True:
        if len(polls) < L_MAX:
            polls.append(await bus.tick(read=A_STATUS, note=f"{tag} 轮询 DONE"))
        else:
            await bus.tick()
        hit = next((p for p in polls if p.data is not None and (p.data & 1)), None)
        if hit is not None:
            return hit.edge - t, polls
        if len(polls) >= L_MAX and all(p.data is not None for p in polls):
            raise AssertionError(
                f"{tag}：沿 {t} 写 PT1 启动的块，在沿 {t + 1}..{t + L_MAX} 发起的 {L_MAX} 次 STATUS 读都没有 DONE=1"
                f"（spec R-1：L ≤ {L_MAX}）；读到 {[hex(p.data) for p in polls]}")


class Stream:
    """按“总线允许的最快节奏”加密一串块（spec §6）：[写 KEY0, KEY1]、写 PT0、写 PT1、每拍读 STATUS 直到应答
    显示 DONE=1、下一拍起连读 CT0、CT1、下一拍即下一块。CT 的应答回来后与 cryptography 逐位比对。"""

    def __init__(self, bus, tag):
        self.bus, self.tag = bus, tag
        self.todo = deque()
        self.checked = 0
        self.lat = []
        self.n = 0

    def _check_ready(self):
        while self.todo and self.todo[0][1].data is not None:
            r0, r1, want, i, key, pt = self.todo.popleft()
            got = join(r0.data, r1.data)
            assert got == want, (
                f"{self.tag} 第 {i} 块：读回 CT0/CT1 = {r0.data:016x} {r1.data:016x}，cryptography 期望 "
                f"{want >> 64:016x} {want & M64:016x}（KEY {key:032x}，PT {pt:032x}；CT0 读在沿 {r0.edge}，CT1 在沿 {r1.edge}）")
            self.checked += 1

    async def block(self, pt, key_now=None, key_eff=None, want=None):
        """key_now：本块前要写的密钥（None 不写）；key_eff：本块实际应使用的密钥（计算期望值）。"""
        bus = self.bus
        i = self.n
        self.n += 1
        t = await start_block(bus, pt, key_now)
        k, _ = await poll_done(bus, t, f"{self.tag} 第 {i} 块")
        self.lat.append(k)
        r0 = await bus.tick(read=A_CT0, note=f"{self.tag} 第 {i} 块 CT0")
        r1 = await bus.tick(read=A_CT1, note=f"{self.tag} 第 {i} 块 CT1")
        if key_eff is None:
            key_eff = key_now
        if want is None:
            want = aes128(key_eff, pt)
        self.todo.append((r0, r1, want, i, key_eff, pt))
        self._check_ready()

    async def finish(self):
        await self.bus.drain()
        self._check_ready()
        assert not self.todo, f"{self.tag}：还有 {len(self.todo)} 块的 CT 读没有应答"
        return self.checked


async def measure_latency(bus, key, pt, tag="测 L"):
    """不用模型：写 PT1（沿 t）后在沿 t+1..t+L_MAX+1 每拍读 STATUS（固定 17 次，与应答无关），
    求 L（第一次 DONE=1 的读的沿 - t），并检查之前都读 0x2（BUSY=1, DONE=0）、之后都读 0x1。返回 L。"""
    t = await start_block(bus, pt, key)
    polls = [await bus.tick(read=A_STATUS, note=f"{tag} 逐拍 STATUS") for _ in range(L_MAX + 1)]
    r0 = await bus.tick(read=A_CT0)
    r1 = await bus.tick(read=A_CT1)
    await bus.drain()
    vals = [p.data for p in polls]
    ks = [p.edge - t for p in polls]
    seq = ", ".join(f"t+{k}:{v:#x}" for k, v in zip(ks, vals))
    L = next((k for k, v in zip(ks, vals) if v & 1), None)
    assert L is not None, f"{tag}：沿 {t} 写 PT1 后沿 t+1..t+{L_MAX + 1} 的 STATUS 读都没有 DONE=1：{seq}"
    assert L_MIN <= L <= L_MAX, f"{tag}：L = {L}，spec R-1 要求 {L_MIN} ≤ L ≤ {L_MAX}：{seq}"
    for k, v in zip(ks, vals):
        want = 0x2 if k < L else 0x1
        assert v == want, (f"{tag}：沿 t+{k} 的 STATUS 读到 {v:#x}，应为 {want:#x}"
                           f"（R-1：t+1..t+L-1 读 BUSY=1、DONE=0；R-5：完成后 DONE=1、BUSY=0，读不清 DONE）；"
                           f"L={L}；逐拍：{seq}")
    want = aes128(key if key is not None else 0, pt)
    got = join(r0.data, r1.data)
    assert got == want, f"{tag}：CT = {got:032x}，cryptography 期望 {want:032x}"
    return L


async def setup_model(bus, rng, tag="测 L"):
    """测出 L，再复位、挂上模型：此后每个读都与模型逐沿比对。"""
    L = await measure_latency(bus, rng.getrandbits(128), rng.getrandbits(128), tag)
    bus.model = Model(L)
    await bus.reset(3)
    return L
