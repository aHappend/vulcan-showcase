"""enc8b10b 的寄存器级、逐沿模型（spec/architecture.md §3 统一规则、§4 寄存器表、§5 条目格式），
码表与解码规则取自 ref8b10b（IEEE 802.3 第 36 条）。

step(op) 模拟一个时钟上升沿：op 是该沿被采样的访问（None：空拍；("w", 索引, 数据)；("r", 索引)），返回读的值
（沿之前的状态，规则 2），写的效果按规则 3/4 落在该沿或下一沿。cocotb 台架和板测向量生成器都用它。
"""

from __future__ import annotations

from collections import deque

import ref8b10b as ref

ID, TX_BYTE, RX_CODE, RD, STATUS, POP, CLEAR, CNT_CERR, CNT_DERR, CNT_KERR, TOTAL = range(11)
NAMES = {ID: "ID", TX_BYTE: "TX_BYTE", RX_CODE: "RX_CODE", RD: "RD", STATUS: "STATUS", POP: "POP",
         CLEAR: "CLEAR", CNT_CERR: "CNT_CERR", CNT_DERR: "CNT_DERR", CNT_KERR: "CNT_KERR", TOTAL: "TOTAL"}
ID_VALUE = 0x454E433842313042  # ASCII "ENC8B10B"
DEPTH = 64
M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1


def entry(code, byte, k, cerr, derr, kerr, erd, drd, src) -> int:
    """§5 的 64 位条目。"""
    return ((code & 0x3FF) | (byte & 0xFF) << 10 | k << 18 | cerr << 19 | derr << 20 | kerr << 21
            | erd << 22 | drd << 23 | src << 24 | 1 << 31)


def fields(v: int) -> str:
    """把 POP 读数按 §5 拆开，给失败信息用。"""
    if v == 0:
        return "空（0）"
    return (f"VALID={v >> 31 & 1} SRC={'RX' if v >> 24 & 1 else 'TX'} CODE={v & 0x3FF:#05x}({ref.to_str(v & 0x3FF)}) "
            f"DBYTE={v >> 10 & 0xFF:#04x} DK={v >> 18 & 1} CERR={v >> 19 & 1} DERR={v >> 20 & 1} "
            f"KERR={v >> 21 & 1} ERD={v >> 22 & 1} DRD={v >> 23 & 1}"
            + (f" 其余位={v & ~0x81FFFFFF & M64:#x}" if v & ~0x81FFFFFF & M64 else ""))


def describe(addr: int, v: int) -> str:
    if addr == POP:
        return fields(v)
    if addr == STATUS:
        return f"LEVEL={v & 0x7F} OVF={v >> 8 & 1}" + (f" 其余位={v & ~0x17F & M64:#x}" if v & ~0x17F & M64 else "")
    if addr == RD:
        return f"ENC_RD={v & 1} DEC_RD={v >> 1 & 1}" + (f" 其余位={v & ~3 & M64:#x}" if v & ~3 & M64 else "")
    return f"{v}"


class RegModel:
    def __init__(self):
        self.reset()

    def reset(self):
        self.enc_rd = 0
        self.dec_rd = 0
        self.stage = None  # (code, src, kerr, erd)：级间寄存器
        self.fifo: deque[int] = deque()
        self.ovf = 0
        self.cnt = [0, 0, 0]  # CERR, DERR, KERR
        self.total = 0

    def read_value(self, addr: int) -> int:
        if addr == ID:
            return ID_VALUE
        if addr == RD:
            return self.enc_rd | self.dec_rd << 1
        if addr == STATUS:
            return len(self.fifo) | self.ovf << 8
        if addr == POP:
            return self.fifo[0] if self.fifo else 0
        if addr in (CNT_CERR, CNT_DERR, CNT_KERR):
            return self.cnt[addr - CNT_CERR]
        if addr == TOTAL:
            return self.total
        return 0  # TX_BYTE、RX_CODE、CLEAR 和未定义的索引

    def step(self, op):
        rdata = None
        is_read = op is not None and op[0] == "r"
        if is_read:
            rdata = self.read_value(op[1])
        # 沿 E：级间寄存器里的码组（沿 E-1 写入）解码、压入、计数（规则 3）
        push, inc, new_dec_rd = None, (0, 0, 0), self.dec_rd
        if self.stage is not None:
            code, src, kerr, erd = self.stage
            byte, k, cerr, derr, drd = ref.decode(code, self.dec_rd)
            push = entry(code, byte, k, cerr, derr, kerr, erd, drd, src)
            inc = (cerr, derr, kerr)
            new_dec_rd = drd
            self.total = (self.total + 1) & M64
        full = len(self.fifo) >= DEPTH  # 看沿之前的 LEVEL
        if is_read and op[1] == POP and self.fifo:
            self.fifo.popleft()
        if push is not None:
            if full:
                self.ovf = 1
            else:
                self.fifo.append(push)
        for i in range(3):
            self.cnt[i] = min(self.cnt[i] + inc[i], M32)  # 饱和不回绕
        self.dec_rd = new_dec_rd
        self.stage = None
        # 沿 E 的写（后发出的访问赢：RD、CLEAR 覆盖上面的更新，规则 4）
        if op is not None and op[0] == "w":
            a, d = op[1], op[2]
            if a == TX_BYTE:
                code, kerr, erd = ref.encode(d & 0xFF, d >> 8 & 1, self.enc_rd)
                self.enc_rd = erd
                self.stage = (code, 0, kerr, erd)
            elif a == RX_CODE:
                self.stage = (d & 0x3FF, 1, 0, 0)
            elif a == RD:
                if d >> 8 & 1:
                    self.enc_rd = d & 1
                if d >> 9 & 1:
                    self.dec_rd = d >> 1 & 1
            elif a == CLEAR:
                if d & 1:
                    self.fifo.clear()
                    self.ovf = 0
                for i in range(3):
                    if d >> (i + 1) & 1:
                        self.cnt[i] = 0
        return rdata
