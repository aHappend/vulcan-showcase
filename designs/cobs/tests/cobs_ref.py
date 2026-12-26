"""COBS 参考模型（Verifier 写，按 Cheshire 和 Baker 论文的 C 代码）。

S. Cheshire, M. Baker, "Consistent Overhead Byte Stuffing", IEEE/ACM Trans. Networking 7(2), 1999,
附录的 StuffData / UnStuffData。

- stuff_data(): StuffData 的逐行翻译（论文写法：以 254 个非 0 字节的块结尾时，最后的 FinishBlock 发出码字 01 的空块）。
- encode(): stuff_data() 再加分隔符 00（spec E-3）。
- encode_short(): 省略写法（结尾 FF 块之后不发 01），只用来造给解码端的合法流（DEC_DIRECT）。
- unstuff_data(): UnStuffData 的逐行翻译（输出末尾多一个 00，由调用者去掉，论文同样如此）。
- FrameDecoder: spec D-2..D-6 的分帧解码器：每个 00 都是分隔符；截断 > 过长 > 空包的分类；坏包丢弃。
"""

ERR_NONE, ERR_TRUNC, ERR_LONG, ERR_EMPTY = 0, 1, 2, 3
MAX_LEN = 1024


def stuff_data(data):
    """StuffData(ptr, length, dst)：返回 dst 中写出的字节（不含分隔符）。"""
    dst = [0]               # dst[0] 是第一个 code_ptr 指向的位置
    code_ptr = 0
    code = 0x01

    def finish_block(c):
        nonlocal code_ptr, code
        dst[code_ptr] = c
        code_ptr = len(dst)
        dst.append(0)       # code_ptr = dst++
        code = 0x01

    for b in data:
        if b == 0:
            finish_block(code)
        else:
            dst.append(b)
            code += 1
            if code == 0xFF:
                finish_block(code)
    finish_block(code)
    return dst[:code_ptr]   # 最后一次 FinishBlock 预留的位置不属于输出


def encode(data):
    """论文写法的编码输出加分隔符 00（ENC_DATA 的期望值）。"""
    return stuff_data(data) + [0]


def encode_short(data):
    """省略写法：论文写法中，若最后一块是只有码字 01 的空块、且它前面是 FF 块，去掉它。"""
    s = stuff_data(data)
    # 找最后一块的起点
    i, starts = 0, []
    while i < len(s):
        starts.append(i)
        i += s[i]
    if len(starts) >= 2 and s[starts[-1]] == 0x01 and s[starts[-2]] == 0xFF:
        s = s[:starts[-1]]
    return s + [0]


def unstuff_data(stuffed):
    """UnStuffData(ptr, length, dst)：返回 dst 写出的字节（末尾有一个多余的 00，若最后一块 code < FF）。"""
    dst, p, end = [], 0, len(stuffed)
    while p < end:
        code = stuffed[p]
        p += 1
        for _ in range(1, code):
            dst.append(stuffed[p])
            p += 1
        if code < 0xFF:
            dst.append(0)
    return dst


def paper_decode_frame(stuffed):
    """论文解码一个帧（不含分隔符）：UnStuffData 后去掉最后一块之后隐含的 00（D-3）。"""
    out = unstuff_data(stuffed)
    # 最后一块 code < FF 时 UnStuffData 多写了一个 00
    i, last = 0, None
    while i < len(stuffed):
        last = stuffed[i]
        i += stuffed[i]
    if last is not None and last < 0xFF:
        out = out[:-1]
    return out


class FrameDecoder:
    """spec D-2..D-5 的解码器状态（不含存储，存储在 cobs_model.Role 里）。

    feed(b) 返回 None（帧未结束或多余的 00）或 (err, bytes)：err 为 ERR_*，bytes 为还原的包（坏包时无意义）。
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.in_frame = False
        self.cnt = 0
        self.ff = False
        self.pend_zero = False
        self.buf = []

    def feed(self, b):
        if b == 0:
            if not self.in_frame:
                return None                      # 包间多余的 00：跳过
            if self.cnt != 0:
                err = ERR_TRUNC
            elif len(self.buf) > MAX_LEN:
                err = ERR_LONG
            elif len(self.buf) == 0:
                err = ERR_EMPTY
            else:
                err = ERR_NONE
            buf = self.buf
            self.reset()
            return err, buf
        if not self.in_frame:
            self.in_frame = True
            self.buf = []
            self.pend_zero = False
            self._code(b)
        elif self.cnt == 0:
            if self.pend_zero:
                self.buf.append(0)
            self._code(b)
        else:
            self.buf.append(b)
            self.cnt -= 1
            if self.cnt == 0:
                self.pend_zero = not self.ff
        return None

    def _code(self, c):
        self.cnt = c - 1
        self.ff = c == 0xFF
        self.pend_zero = self.cnt == 0 and not self.ff


def decode_stream(stream):
    """一个字节流里由 00 结束的每个帧：[(err, bytes)]；最后一个 00 之后的字节还不是帧。"""
    d, out = FrameDecoder(), []
    for b in stream:
        r = d.feed(b)
        if r is not None:
            out.append(r)
    return out


def selfcheck():
    """和 spec E-3、D-5 的手算例子核对；和论文 UnStuffData 互相核对。失败时抛 AssertionError。"""
    h = lambda s: [int(x, 16) for x in s.split()]
    # E-3
    assert encode(h("11 22 00 33")) == h("03 11 22 02 33 00")
    assert encode([0]) == h("01 01 00")
    assert encode([0x11] * 254) == [0xFF] + [0x11] * 254 + [0x01, 0x00]
    assert encode([0x11] * 255) == [0xFF] + [0x11] * 254 + [0x02, 0x11, 0x00]
    assert encode_short([0x11] * 254) == [0xFF] + [0x11] * 254 + [0x00]
    assert encode([0x11] * 253) == [0xFE] + [0x11] * 253 + [0x00]
    assert encode([0, 0]) == h("01 01 01 00")
    assert encode([0x11] * 508) == ([0xFF] + [0x11] * 254) * 2 + [0x01, 0x00]
    # 输出长度 = L + FF 块数 + 1（最后一块的码字）+ 1（分隔符）；1024 字节最多 4 个 FF 块：1030 ≤ E-3 的 1031
    assert len(encode([0x11] * 1024)) == 1030
    assert len(encode([0x11] * 1016 + [0] * 8)) == 1030
    # D-5
    assert decode_stream(h("03 11 00 02 22 00")) == [(ERR_TRUNC, [0x11]), (ERR_NONE, [0x22])]
    r = decode_stream(h("03 11 00 22 00"))
    assert [e for e, _ in r] == [ERR_TRUNC, ERR_TRUNC], r      # 用户的例子：错误计数 +2
    r = decode_stream(h("00 00 01 00 02 33 00"))
    assert [e for e, _ in r] == [ERR_EMPTY, ERR_NONE] and r[1][1] == [0x33], r
    # D-4 过长：5 个 FF 块再 00
    r = decode_stream(([0xFF] + [0x11] * 254) * 5 + [0])
    assert [e for e, _ in r] == [ERR_LONG]
    # 1024 个 0：01 × 1025 是好包，01 × 1026 是过长
    assert decode_stream([1] * 1025 + [0]) == [(ERR_NONE, [0] * 1024)]
    assert [e for e, _ in decode_stream([1] * 1026 + [0])] == [ERR_LONG]
    # 两种 254 结尾写法还原相同
    for n in (254, 508, 762, 1016):
        p = [0x5A] * n
        assert decode_stream(encode(p)) == [(ERR_NONE, p)]
        assert decode_stream(encode_short(p)) == [(ERR_NONE, p)]
        assert encode_short(p) != encode(p)
    # 编码 / 论文解码 / 分帧解码三者一致
    import random
    rng = random.Random(1)
    for _ in range(2000):
        n = rng.randint(1, MAX_LEN)
        p0 = rng.choice([0.0, 0.003, 0.05, 0.5, 1.0])
        p = [0 if rng.random() < p0 else rng.randint(1, 255) for _ in range(n)]
        e = encode(p)
        assert 0 not in e[:-1] and e[-1] == 0
        assert paper_decode_frame(e[:-1]) == p
        assert decode_stream(e) == [(ERR_NONE, p)]
        es = encode_short(p)
        assert decode_stream(es) == [(ERR_NONE, p)]
        assert paper_decode_frame(es[:-1]) == p
    return True


if __name__ == "__main__":
    selfcheck()
    print("cobs_ref selfcheck ok")
