# Builder 台架：经寄存器总线驱动 shifter32，对照参考模型（spec §2），不证明任何要求。
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, FallingEdge

TOP = "shifter32"
M32 = 0xFFFFFFFF


def ref(op, a, b, s):
    s &= 31
    op &= 7
    if op == 0:
        return (a << s) & M32
    if op == 1:
        return a >> s
    if op == 2:
        v = a - (1 << 32) if a & 0x80000000 else a
        return (v >> s) & M32
    if op == 3:
        return ((a << s) | (a >> (32 - s))) & M32 if s else a
    if op == 4:
        return ((a >> s) | (a << (32 - s))) & M32 if s else a
    if op == 5:
        return (((a << 32) | b) >> s) & M32
    return 0


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.pending = []   # (edge_index_due, expected)
        self.edge = 0
        self.regs = [0, 0, 0, 0]
        self.errors = 0
        self.checked = 0

    def model_read(self, addr):
        a, b, s, op = self.regs
        if addr == 0: return a
        if addr == 1: return b
        if addr == 2: return s
        if addr == 3: return op
        if addr == 4: return ref(op, a, b, s)
        if addr == 7: return 0x53483332
        return 0

    async def cycle(self, kind=None, addr=0, data=0):
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_read.value = 1 if kind == "r" else 0
        d.reg_write.value = 1 if kind == "w" else 0
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await RisingEdge(d.clk)
        self.edge += 1
        # 这一沿采样了请求
        if kind == "r":
            self.pending.append((self.edge + 2, self.model_read(addr), addr))
        if kind == "w":
            if addr == 0: self.regs[0] = data & M32
            if addr == 1: self.regs[1] = data & M32
            if addr == 2: self.regs[2] = data & 31
            if addr == 3: self.regs[3] = data & 7
        await ReadOnly()
        # 沿 self.edge 后的 rvalid
        rv = int(d.reg_rvalid.value)
        due = [p for p in self.pending if p[0] == self.edge]
        if due:
            assert rv == 1, f"edge {self.edge}: rvalid 0, expected reply"
            got = int(d.reg_rdata.value)
            exp = due[0][1]
            self.checked += 1
            if got != exp:
                self.errors += 1
                d._log.error(f"addr {due[0][2]} got {got:#x} exp {exp:#x}")
            self.pending.remove(due[0])
        else:
            assert rv == 0, f"edge {self.edge}: unexpected rvalid"


@cocotb.test()
async def bench_random(dut):
    random.seed(1)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    bus = Bus(dut)
    # 复位后立即读 RESULT 和全部寄存器
    for addr in [4, 0, 1, 2, 3, 7, 5, 6, 0x3FFFF]:
        await bus.cycle("r", addr)
    E = [0, M32, 0x80000000, 0x7FFFFFFF, 1, 0x55555555]
    for i in range(20000):
        k = random.random()
        if k < 0.45:
            addr = random.choice([0, 1, 2, 3, 0, 1, 2, 3, 4, 7, 5, random.randrange(1 << 18)])
            if addr in (0, 1):
                data = random.choice(E) if random.random() < 0.2 else random.getrandbits(64)
            elif addr == 3:
                data = random.randrange(16)
            else:
                data = random.getrandbits(64)
            await bus.cycle("w", addr, data)
        elif k < 0.85:
            await bus.cycle("r", random.choice([4, 4, 4, 0, 1, 2, 3, 7, random.randrange(1 << 18)]))
        else:
            await bus.cycle(None)
    for _ in range(5):
        await bus.cycle(None)
    dut._log.info(f"checked {bus.checked} reads, errors {bus.errors}")
    assert bus.errors == 0
