"""eth_frame_check 的独立 Python 参考模型与帧生成器。

按 spec/architecture.md 第 4 节（寄存器表）和第 5 节（帧的判定）写成，用 zlib.crc32 计算 FCS，
与 RTL 的实现方式无关。仿真测试（test_eth_frame_check.py）和板测向量生成程序
（gen_board_vectors.py）都用这一个模型。
"""
import zlib

ID_VALUE = 0x45544846  # "ETHF"

REG_ID, REG_DATA, REG_END, REG_CTRL = 0, 1, 2, 3
REG_GOOD, REG_FCS_ERR, REG_RUNT, REG_OVERSIZE = 4, 5, 6, 7
REG_LAST, REG_STATUS = 8, 9
REG_NAMES = {0: "ID", 1: "DATA", 2: "END", 3: "CTRL", 4: "GOOD", 5: "FCS_ERR",
             6: "RUNT", 7: "OVERSIZE", 8: "LAST", 9: "STATUS"}

CLS_GOOD, CLS_FCS, CLS_RUNT, CLS_OVER = 0, 1, 2, 3
CLS_NAMES = {0: "好帧", 1: "FCS错", 2: "过短", 3: "过长"}
CLS_REG = {CLS_GOOD: REG_GOOD, CLS_FCS: REG_FCS_ERR, CLS_RUNT: REG_RUNT, CLS_OVER: REG_OVERSIZE}

M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1


def reg_name(a):
    return REG_NAMES.get(a, f"未定义({a:#x})")


# ---------------------------------------------------------------- 判定（spec 第 5 节）
def classify(b):
    """一帧字节 b[0..L-1] 的判定结果。"""
    L = len(b)
    vlan = L >= 14 and b[12] == 0x81 and b[13] == 0x00
    bcast = L >= 6 and b[0] == 0xFF and b[1] == 0xFF and b[2] == 0xFF and \
        b[3] == 0xFF and b[4] == 0xFF and b[5] == 0xFF
    mcast = L >= 6 and (b[0] & 1) == 1 and not bcast
    fcs_ok = L >= 4 and zlib.crc32(bytes(b[:L - 4])) == int.from_bytes(bytes(b[L - 4:]), "little")
    limit = 1522 if vlan else 1518
    if L < 64:
        cls = CLS_RUNT
    elif L > limit:
        cls = CLS_OVER
    elif not fcs_ok:
        cls = CLS_FCS
    else:
        cls = CLS_GOOD
    return {"L": L, "vlan": vlan, "bcast": bcast, "mcast": mcast, "fcs_ok": fcs_ok, "cls": cls}


def last_word(info):
    """LAST 寄存器的值：[15:0] 长度（饱和 65535），[16] 广播，[17] 组播，[18] VLAN，[21:20] 分类，[31] 结束过一帧。"""
    return (min(info["L"], 0xFFFF) | (int(info["bcast"]) << 16) | (int(info["mcast"]) << 17)
            | (int(info["vlan"]) << 18) | (info["cls"] << 20) | (1 << 31))


def fmt_last(v):
    """LAST 的值按字段写出来，失败消息里用。"""
    if v is None:
        return "None"
    other = v & ~((0xFFFF) | (7 << 16) | (3 << 20) | (1 << 31)) & M64
    s = (f"{v:#x}(L={v & 0xFFFF} 广播={(v >> 16) & 1} 组播={(v >> 17) & 1} VLAN={(v >> 18) & 1} "
         f"分类={(v >> 20) & 3}:{CLS_NAMES[(v >> 20) & 3]} 结束过={(v >> 31) & 1}")
    if other:
        s += f" 多余位={other:#x}"
    return s + ")"


def status_word(n_bytes):
    return (1 if n_bytes > 0 else 0) | (min(n_bytes, 0xFFFF) << 16)


# ---------------------------------------------------------------- 寄存器级模型（spec 第 4、6 节）
class RegModel:
    """寄存器语义：write() 按总线写入的先后作用，read() 给出当前值（R-5 的 8 拍窗口由测试台处理）。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.cnt = [0, 0, 0, 0]   # GOOD, FCS_ERR, RUNT, OVERSIZE
        self.last = 0
        self.cur = bytearray()
        self.frames = []          # 每帧的 classify() 结果（含复位以来的）

    def status(self):
        return status_word(len(self.cur))

    def read(self, a):
        if a == REG_ID:
            return ID_VALUE
        if REG_GOOD <= a <= REG_OVERSIZE:
            return self.cnt[a - REG_GOOD]
        if a == REG_LAST:
            return self.last
        if a == REG_STATUS:
            return self.status()
        return 0   # DATA/END/CTRL（只写）和未定义地址读 0

    def write(self, a, d):
        """作用一次写，返回值变了的只读寄存器编号。"""
        changed = []
        if a == REG_DATA:
            s0 = self.status()
            self.cur += (d & M64).to_bytes(8, "little")
            if self.status() != s0:
                changed.append(REG_STATUS)
        elif a == REG_END:
            n = min((d >> 56) & 0xF, 7)
            if n:
                self.cur += (d & ((1 << (8 * n)) - 1)).to_bytes(n, "little")
            info = classify(self.cur)
            self.frames.append(info)
            k = info["cls"]
            self.cnt[k] = (self.cnt[k] + 1) & M32
            changed.append(CLS_REG[k])
            lw = last_word(info)
            if lw != self.last:
                self.last = lw
                changed.append(REG_LAST)
            if self.cur:
                changed.append(REG_STATUS)
            self.cur = bytearray()
        elif a == REG_CTRL:
            if d & 1:
                for i in range(4):
                    if self.cnt[i]:
                        self.cnt[i] = 0
                        changed.append(REG_GOOD + i)
        # 只读寄存器和未定义地址的写无效
        return changed


# ---------------------------------------------------------------- 帧的构造
NEAR_TAGS = [0x88A8, 0x9100, 0x8101, 0x8000, 0x0081, 0x8180, 0x0100, 0x81FF, 0xC100]
COMMON_TYPES = [0x0800, 0x86DD, 0x0806, 0x88CC, 0x0042, 0x05DC, 0x0600, 0x88F7]


def _dst(rng, kind):
    if kind == "bcast":
        return bytes([0xFF] * 6)
    if kind == "near_bcast":   # 5 个 FF 加 1 个不是 FF 的字节（第 0 字节的 bit0 可能是 0 或 1）
        d = [0xFF] * 6
        d[rng.randrange(6)] = rng.randrange(0xFF)
        return bytes(d)
    d = [rng.randrange(256) for _ in range(6)]
    if kind == "mcast":
        d[0] |= 1
        if d == [0xFF] * 6:
            d[5] = 0xFE
    else:  # ucast
        d[0] &= 0xFE
    return bytes(d)


def build_frame(rng, L, vlan, addr="ucast", fcs_good=True, ethertype=None):
    """长度 L 的帧：目的地址按 addr，vlan 时第 12、13 字节 81 00，FCS 正确（fcs_good）或改坏 1 位。

    L < 18 且 vlan 时，标签字节和 FCS 字节重叠：fcs_good 时改源地址直到 CRC 给出 81 00（穷举，确定性）。
    L < 4 时没有 FCS，两种变体只是不同的字节。
    """
    if ethertype is None:
        ethertype = rng.choice(COMMON_TYPES)
    hdr = bytearray(_dst(rng, addr) + bytes(rng.randrange(256) for _ in range(6)))
    if vlan:
        hdr += bytes([0x81, 0x00, rng.randrange(256), rng.randrange(256)])
    hdr += ethertype.to_bytes(2, "big")
    need = max(L - 4, 0)
    body = bytearray(hdr[:need])
    if need > len(body):
        body += rng.randbytes(need - len(body))
    if L < 4:
        f = bytearray((hdr + rng.randbytes(4))[:L])
        if not fcs_good and L > 0:
            f[rng.randrange(L)] ^= 1 << rng.randrange(8)
        return bytes(f)
    f = bytearray(body + zlib.crc32(bytes(body)).to_bytes(4, "little"))
    if vlan and L < 18:
        if fcs_good:
            # 标签字节落在 FCS 上：改源地址（第 6..11 字节里在 body 中的那些）直到 CRC 给出 81 00
            found = False
            while not found:
                body[8] = rng.randrange(256)
                for x in range(65536):
                    body[6], body[7] = x & 0xFF, x >> 8
                    f = bytearray(body + zlib.crc32(bytes(body)).to_bytes(4, "little"))
                    if f[12] == 0x81 and f[13] == 0x00:
                        found = True
                        break
        else:
            f[12], f[13] = 0x81, 0x00
            if zlib.crc32(bytes(f[:L - 4])) == int.from_bytes(f[L - 4:], "little"):
                f[L - 4 if L - 4 not in (12, 13) else 11] ^= 0x01
        assert classify(f)["vlan"]
        assert classify(f)["fcs_ok"] == fcs_good, (L, fcs_good)
        return bytes(f)
    if not fcs_good:
        i = L - 4 + rng.randrange(4)
        f[i] ^= 1 << rng.randrange(8)
    return bytes(f)


def corrupt(rng, f):
    """随机改坏 1 到 8 位：多数改在 FCS 字节上，一部分改在帧头之后的数据上。"""
    f = bytearray(f)
    L = len(f)
    if L == 0:
        return bytes(f)
    k = rng.choice([1, 1, 1, 2, 2, 3, 4, 5, 8])
    for _ in range(k):
        if L >= 4 and (rng.random() < 0.75 or L <= 22):
            i = L - 4 + rng.randrange(4)
        elif L > 22:
            i = 18 + rng.randrange(L - 22)   # 帧头之后、FCS 之前
        else:
            i = rng.randrange(L)
        f[i] ^= 1 << rng.randrange(8)
    return bytes(f)


def random_frame(rng):
    """一个随机帧（合同假设的分布，见 notes/test-plan.md）。返回 (bytes, 生成意图)。"""
    vlan = rng.random() < 0.30
    limit = 1522 if vlan else 1518
    r = rng.random()
    if r < 0.10:                      # 过短
        lo = 14 if vlan else 0
        L = rng.randrange(lo, 64) if rng.random() < 0.8 else rng.choice([lo, lo + 1, 4, 5, 6, 62, 63])
        L = max(L, lo)
        lclass = "runt"
    elif r < 0.20:                    # 过长
        if rng.random() < 0.5:
            L = limit + 1 + rng.randrange(16)
        else:
            L = rng.randint(limit + 1, 2000)
        lclass = "over"
    else:                             # 合法长度，偏重边界
        q = rng.random()
        if q < 0.25:
            L = rng.randint(64, 80)
        elif q < 0.50:
            L = rng.randint(limit - 24, limit)
        else:
            L = rng.randint(64, limit)
        lclass = "legal"
    a = rng.random()
    addr = "ucast" if a < 0.40 else "mcast" if a < 0.70 else "bcast" if a < 0.92 else "near_bcast"
    ethertype = None
    if not vlan and rng.random() < 0.15:
        ethertype = rng.choice(NEAR_TAGS)
    # L < 18 的带标签帧是过短，FCS 不影响结果：不去穷举正确的 FCS
    f = build_frame(rng, L, vlan, addr, not (vlan and L < 18), ethertype)
    bad = rng.random() < 0.20
    if bad:
        f = corrupt(rng, f)
        if vlan and L >= 14:          # 改坏的位不碰标签（标签字节可能在 FCS 上，L < 18 时）
            f = bytearray(f)
            f[12], f[13] = 0x81, 0x00
            f = bytes(f)
    return f, {"vlan": vlan, "lclass": lclass, "addr": addr, "corrupted": bad}


# ---------------------------------------------------------------- 帧到总线写
def encode(f, rng=None, variants=False):
    """帧 f 写成总线写的列表 [(addr, wdata)]：q 次 DATA，再 END（n = L mod 8，n 个字节在低位）。

    variants=True 时（rng 给定）：END 的忽略位（[55:8n]、[63:60]）随机放垃圾；n=7 时一半用 n 字段 8..15（按 7）。
    """
    L = len(f)
    q, n = divmod(L, 8)
    w = [(REG_DATA, int.from_bytes(f[8 * i:8 * i + 8], "little")) for i in range(q)]
    tail = int.from_bytes(f[8 * q:], "little") if n else 0
    nf = n
    if variants and rng is not None:
        if n == 7 and rng.random() < 0.5:
            nf = rng.randint(8, 15)
        if rng.random() < 0.15:
            g = rng.getrandbits(64)
            keep = (1 << (8 * n)) - 1
            ign = (((1 << 56) - 1) & ~keep) | (0xF << 60)
            tail |= g & ign
    w.append((REG_END, tail | (nf << 56)))
    return w


def decode_frames(writes):
    """把一串写按寄存器语义重新解释成帧（生成程序自检用）。"""
    m = RegModel()
    for a, d in writes:
        m.write(a, d)
    return m


# ---------------------------------------------------------------- 边界扫描（BOUNDARY）
def boundary_frames(rng):
    """BOUNDARY 的帧：[(名字, bytes)]。

    不带标签 L=0..80、1500..1530，带标签 L=14..80、1500..1530，每个长度 FCS 正确和错误各一帧（420 帧）；
    另外合法长度的帧上 FCS 4 个字节各自被改坏（每个字节 bit0、bit7、随机非零三种）。
    """
    out = []
    addrs = ["ucast", "mcast", "bcast", "near_bcast"]
    i = 0
    for vlan, lens in ((False, list(range(0, 81)) + list(range(1500, 1531))),
                       (True, list(range(14, 81)) + list(range(1500, 1531)))):
        for L in lens:
            for good in (True, False):
                addr = addrs[i % 4]
                i += 1
                et = None
                if not vlan and i % 3 == 0:
                    et = NEAR_TAGS[(i // 3) % len(NEAR_TAGS)]
                f = build_frame(rng, L, vlan, addr, good, et)
                if not vlan and L == 13:
                    # 只有半个标签（b[12]=0x81，没有 b[13]）：L < 14 一律不带标签。
                    # b[12] 是 FCS 的最高字节：正确变体换源地址直到 CRC 给出 0x81
                    while f[12] != 0x81:
                        f = build_frame(rng, L, vlan, addr, good, et)
                        if not good:
                            f = bytearray(f)
                            f[12] = 0x81
                            f = bytes(f)
                info = classify(f)
                assert info["vlan"] == vlan, (L, vlan)
                if L >= 4:
                    assert info["fcs_ok"] == good, (L, vlan, good)
                out.append((f"sweep vlan={int(vlan)} L={L} fcs={'正确' if good else '错误'}", f))
    n_sweep = len(out)
    for vlan, L in ((False, 64), (False, 65), (False, 1000), (False, 1518), (True, 64), (True, 68), (True, 1522)):
        base = build_frame(rng, L, vlan, addrs[L % 4], True)
        for k in range(4):
            for x in (0x01, 0x80, rng.randrange(1, 255) | 0x02):
                f = bytearray(base)
                f[L - 4 + k] ^= x
                f = bytes(f)
                assert not classify(f)["fcs_ok"]
                out.append((f"FCS 字节 {k} 改坏(^{x:#04x}) vlan={int(vlan)} L={L}", f))
    return out, n_sweep
