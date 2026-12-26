"""cobs role 的寄存器级模型（spec/architecture.md §3、§4、R-3、E-1..E-5、D-1..D-9），不含时序。

一个操作（ENC_COMMIT、DEC_GO）被接受后挂起（pending），finish() 时一次做完；挂起期间的写按 busy=1 处理（R-3）。
仿真测试和板测向量生成器都用它算期望值。
"""

from cobs_ref import FrameDecoder, encode, ERR_NONE, ERR_TRUNC, ERR_LONG, ERR_EMPTY, MAX_LEN

M64 = (1 << 64) - 1

ID, STATUS, MODE, STICKY_CLEAR, ENC_COMMIT, DEC_GO, RES_CLEAR = 0x0, 0x1, 0x2, 0x3, 0x4, 0x5, 0x6
ENC_LEN, RES_COUNT, RES_LEN0 = 0x8, 0x9, 0xA
ENC_COUNT, GOOD_COUNT, ERR_COUNT, ERR_TRUNC_R, ERR_LONG_R, ERR_EMPTY_R = 0x10, 0x11, 0x12, 0x13, 0x14, 0x15
OVF_COUNT, REJ_COUNT, DEC_BYTES = 0x16, 0x17, 0x18
TX_DATA, DIN_DATA, ENC_DATA, RES_DATA, WAIT = 0x1000, 0x2000, 0x4000, 0x5000, 0x20000
TX_WORDS, DIN_WORDS, ENC_WORDS, RES_WORDS_PER_SLOT = 128, 1024, 256, 128
ID_VALUE = 0x434F_4253_0001_0000

NAMES = {ID: "ID", STATUS: "STATUS", MODE: "MODE", ENC_LEN: "ENC_LEN", RES_COUNT: "RES_COUNT",
         ENC_COUNT: "ENC_COUNT", GOOD_COUNT: "GOOD_COUNT", ERR_COUNT: "ERR_COUNT", ERR_TRUNC_R: "ERR_TRUNC",
         ERR_LONG_R: "ERR_LONG", ERR_EMPTY_R: "ERR_EMPTY", OVF_COUNT: "OVF_COUNT", REJ_COUNT: "REJ_COUNT",
         DEC_BYTES: "DEC_BYTES"}
for _k in range(4):
    NAMES[RES_LEN0 + _k] = f"RES_LEN[{_k}]"


def reg_name(a):
    if a in NAMES:
        return NAMES[a]
    if ENC_DATA <= a < ENC_DATA + ENC_WORDS:
        return f"ENC_DATA[{a - ENC_DATA}]"
    if RES_DATA <= a < RES_DATA + 4 * RES_WORDS_PER_SLOT:
        w = a - RES_DATA
        return f"RES_DATA[slot {w // RES_WORDS_PER_SLOT} word {w % RES_WORDS_PER_SLOT}]"
    if a >= WAIT:
        return f"WAIT({a:#x})"
    return f"reg {a:#x}"


# 忙时被拒绝的写（R-3）
BUSY_REJECTED = {MODE, ENC_COMMIT, DEC_GO, RES_CLEAR}


def is_window(a, base, words):
    return base <= a < base + words


def pack(data, i0=0):
    """字节 data[i0..i0+7] 装成一个 64 位字（bits 7:0 最早）；不足 8 个时高位补 0。"""
    v = 0
    for i, b in enumerate(data[i0:i0 + 8]):
        v |= (b & 0xFF) << (8 * i)
    return v


def words_of(data, pad=None):
    """字节装成字；pad：不足 8 字节的最后一个字里多余字节的值（list），默认 0。"""
    out = []
    for w in range((len(data) + 7) // 8):
        chunk = list(data[8 * w:8 * w + 8])
        if len(chunk) < 8 and pad is not None:
            chunk += list(pad[:8 - len(chunk)])
        out.append(pack(chunk))
    return out


class Role:
    def __init__(self):
        self.txbuf = [0] * 1024
        self.dinbuf = [0] * 8192
        self.encbuf = [0] * 2048
        self.resbuf = [[0] * 1024 for _ in range(4)]
        self.reset()

    def reset(self):
        """R-4：寄存器回到复位值；缓冲区 RAM 不复位。"""
        self.mode = 0
        self.enc_len = 0
        self.res_count = 0
        self.res_len = [0] * 4
        self.cnt = {k: 0 for k in (ENC_COUNT, GOOD_COUNT, ERR_COUNT, ERR_TRUNC_R, ERR_LONG_R, ERR_EMPTY_R,
                                   OVF_COUNT, REJ_COUNT, DEC_BYTES)}
        self.rej = self.err = self.ovf = 0
        self.last_err = 0
        self.dec = FrameDecoder()
        self.pending = None
        self.results = []        # 每个结束的帧：(err, bytes, stored_slot or None)

    # ---- 状态 ----
    @property
    def busy(self):
        return 1 if self.pending is not None else 0

    def status(self):
        return (self.busy | (self.mode << 1) | (self.rej << 2) | (self.err << 3) | (self.ovf << 4)
                | (int(self.dec.in_frame) << 5) | (int(self.res_count == 4) << 6) | (self.res_count << 8)
                | (self.last_err << 16))

    def _inc(self, k, n=1):
        self.cnt[k] = (self.cnt[k] + n) & M64

    def _reject(self):
        self._inc(REJ_COUNT)
        self.rej = 1

    # ---- 写 ----
    def write(self, a, v):
        v &= M64
        if a == STICKY_CLEAR:
            self.rej = self.err = self.ovf = 0
            self.last_err = 0
            return
        busy = self.pending is not None
        tx = is_window(a, TX_DATA, TX_WORDS)
        din = is_window(a, DIN_DATA, DIN_WORDS)
        if busy and (tx or din or a in BUSY_REJECTED):
            self._reject()
            return
        if tx or din:
            buf, base = (self.txbuf, TX_DATA) if tx else (self.dinbuf, DIN_DATA)
            w = a - base
            for i in range(8):
                buf[8 * w + i] = (v >> (8 * i)) & 0xFF
        elif a == MODE:
            self.mode = v & 1
            self.dec.reset()
        elif a == RES_CLEAR:
            self.res_count = 0
            self.res_len = [0] * 4
            self.dec.reset()
        elif a == ENC_COMMIT:
            if 1 <= v <= MAX_LEN:
                self.enc_len = 0
                self.pending = ("enc", v)
            else:
                self._reject()
        elif a == DEC_GO:
            if self.mode == 0 and 1 <= v <= 8192:
                self.pending = ("dec", v)
            else:
                self._reject()
        # 其他索引：无作用

    def finish(self):
        """挂起的操作做完（busy 清 0）。"""
        if self.pending is None:
            return
        kind, n = self.pending
        if kind == "enc":
            out = encode(self.txbuf[:n])
            self.encbuf[:len(out)] = out
            self.enc_len = len(out)
            if self.mode == 1:
                for b in out:
                    self._dec_byte(b)
            self._inc(ENC_COUNT)
        else:
            for b in self.dinbuf[:n]:
                self._dec_byte(b)
        self.pending = None

    def _dec_byte(self, b):
        self._inc(DEC_BYTES)
        r = self.dec.feed(b)
        if r is None:
            return
        err, data = r
        if err == ERR_NONE:
            if self.res_count < 4:
                k = self.res_count
                self.resbuf[k][:len(data)] = data
                self.res_len[k] = len(data)
                self.res_count += 1
                self._inc(GOOD_COUNT)
                self.results.append((err, data, k))
            else:
                self._inc(OVF_COUNT)
                self.ovf = 1
                self.results.append((err, data, None))
        else:
            self._inc(ERR_COUNT)
            self._inc({ERR_TRUNC: ERR_TRUNC_R, ERR_LONG: ERR_LONG_R, ERR_EMPTY: ERR_EMPTY_R}[err])
            self.err = 1
            self.last_err = err
            self.results.append((err, data, None))

    # ---- 读 ----
    def read(self, a):
        if a == ID:
            return ID_VALUE
        if a == STATUS or a >= WAIT:
            return self.status()
        if a == MODE:
            return self.mode
        if a == ENC_LEN:
            return self.enc_len
        if a == RES_COUNT:
            return self.res_count
        if RES_LEN0 <= a < RES_LEN0 + 4:
            k = a - RES_LEN0
            return self.res_len[k] if k < self.res_count else 0
        if a in self.cnt:
            return self.cnt[a]
        if is_window(a, ENC_DATA, ENC_WORDS):
            w = a - ENC_DATA
            return pack([self.encbuf[8 * w + i] if 8 * w + i < self.enc_len else 0 for i in range(8)])
        if is_window(a, RES_DATA, 4 * RES_WORDS_PER_SLOT):
            k, w = divmod(a - RES_DATA, RES_WORDS_PER_SLOT)
            if k >= self.res_count:
                return 0
            n = self.res_len[k]
            return pack([self.resbuf[k][8 * w + i] if 8 * w + i < n else 0 for i in range(8)])
        return 0


def enc_bound(L):
    """E-5：COMMIT 被接受到 busy 清 0 的上限（拍）。"""
    return 2 * L + (L + 253) // 254 + 64


def dec_bound(N):
    """D-7：DEC_GO 被接受到 busy 清 0 的上限（拍）。"""
    return N + 32


def wait_count(bound):
    """W-2：WAIT 读的次数。"""
    return (bound + 64 + 959) // 960 + 1
