"""Verifier 自带的 biquad 整数参考模型（与 spec/biquad_ref.py 等价，独立写成）。

只用标准库。算术按合同：
    acc  = b0*x + b1*x1 + b2*x2 - a1*y1 - a2*y2       （精确整数）
    y    = sat16((acc + 2^13) >> 14)                  （Python 的 >> 是算术右移：正好一半向正无穷）
    存回 y1 的是舍入并饱和后的 16 位 y
系数以有符号整数给出（Q2.14：值 = c / 2^14）。test_filter 用 streams.json 的 y_sha256 核对本模型。
"""

import hashlib
import json
import os

ACC_BOUND = 5 * 2 ** 30


def s16(w):
    """16 位字 -> 有符号整数。"""
    w &= 0xFFFF
    return w - 0x10000 if w & 0x8000 else w


def sat16(v):
    if v > 32767:
        return 32767
    if v < -32768:
        return -32768
    return v


def step(coefs, state, x):
    """返回 (y, acc, 新状态)。coefs = (b0,b1,b2,a1,a2) 有符号整数，state = (x1,x2,y1,y2)。"""
    b0, b1, b2, a1, a2 = coefs
    x1, x2, y1, y2 = state
    acc = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
    if not (-ACC_BOUND <= acc <= ACC_BOUND):
        raise AssertionError("model: |acc| > 5*2^30 (%d)" % acc)
    y = sat16((acc + 8192) >> 14)
    return y, acc, (x, x1, y, y1)


def run(coefs, xs, state=(0, 0, 0, 0)):
    ys = []
    for x in xs:
        y, _, state = step(coefs, state, x)
        ys.append(y)
    return ys


def run_acc(coefs, xs, state=(0, 0, 0, 0)):
    out = []
    for x in xs:
        y, acc, state = step(coefs, state, x)
        out.append((acc, y))
    return out


def run_snap(items, state=(0, 0, 0, 0)):
    """items: 每个采样一项 (coefs, x)，每个采样用它自己的系数快照。返回 y 列表。"""
    ys = []
    for coefs, x in items:
        y, _, state = step(coefs, state, x)
        ys.append(y)
    return ys


def out_word(y):
    """OUT 寄存器的期望字：VALID 在位 16，y 的低 16 位不做符号扩展。"""
    return 0x10000 | (y & 0xFFFF)


def y_sha256(ys):
    """与 spec/biquad_ref.py 的 y_sha256 同一算法：sha256(json.dumps(ys))。"""
    return hashlib.sha256(json.dumps(ys).encode()).hexdigest()


def find_streams():
    """streams.json：测试在 tests/ 下运行，从 ../spec/streams.json 打开；生成器从工作区根目录运行。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for p in ("../spec/streams.json", os.path.join(here, "..", "spec", "streams.json"), "spec/streams.json"):
        if os.path.exists(p):
            return p
    raise FileNotFoundError("spec/streams.json not found (declared in READS)")


def load_streams(path=None):
    with open(path or find_streams()) as f:
        doc = json.load(f)
    return doc["streams"]


TYPES = ("lowpass", "highpass", "bandpass", "notch")
INPUTS = ("impulse", "step", "sine", "noise")


def check_streams(streams):
    """流的组成：4 类 × 4 组 × 4 种输入，每条 1,024 个采样，次序为 (类型, 组号, 输入)；
    本模型的输出与 y_sha256 一致；每条输出不全相同。返回每条流的期望 y 列表。"""
    assert len(streams) == 64, "streams.json: %d streams, want 64" % len(streams)
    expected = []
    i = 0
    for t in TYPES:
        for k in range(4):
            coefs0 = None
            for inp in INPUTS:
                s = streams[i]
                assert (s["ftype"], s["set"], s["input"]) == (t, k, inp), \
                    "stream %d is %s/%s/%s, want %s/%d/%s" % (i, s["ftype"], s["set"], s["input"], t, k, inp)
                assert len(s["x"]) == 1024, "stream %s: %d samples, want 1024" % (s["id"], len(s["x"]))
                assert all(-32768 <= v <= 32767 for v in s["x"]), "stream %s: sample out of range" % s["id"]
                assert [w & 0xFFFF for w in s["coefs"]] == s["coef_words"], "stream %s: coef words" % s["id"]
                if coefs0 is None:
                    coefs0 = s["coefs"]
                assert s["coefs"] == coefs0, "stream %s: coefficient set differs within set" % s["id"]
                ys = run(s["coefs"], s["x"])
                assert y_sha256(ys) == s["y_sha256"], \
                    "bench model disagrees with spec y_sha256 on stream %s" % s["id"]
                assert len(set(ys)) > 1, "stream %s: constant expected output" % s["id"]
                expected.append(ys)
                i += 1
    return expected
