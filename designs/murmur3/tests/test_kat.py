"""KAT：在单元上按 SMHasher VerificationTest 的过程算，最终值等于原作者公布的 0xB0F57EE3。

过程（src/KeysetTest.cpp:13-60，web/3cf9522f...txt）：key[i] = i 之后 hash(key, i, 256-i)，即第 i 个键是
{0,1,...,i-1}（长度 i，种子 256-i），i = 0..255；256 个 32 位哈希按小端拼成 1,024 字节，用种子 0 再求哈希。
期望值 0xB0F57EE3 出自 src/main.cpp:78（web/3a5600ee...txt），是常数，不来自参考模型。
最后一段的 1,024 字节用**单元读回**的 256 个哈希拼成。
缓冲区的内容照 C 程序的 key[] 数组：key[0..i] = 0..i，其后为 0（第 i 个字节写了但不在键里）。
"""

import cocotb

from mmh3_bus import BUSY, CONTROL, COUNT, DONE, HASH, START, STATUS, Bus
from mmh3_ref import KAT_VALUE, murmur3_x86_32, selfcheck

TOP = "murmur3"
METRICS = {}

selfcheck()


@cocotb.test()
async def test_kat(dut):
    bus = Bus(dut)
    bus.start_clock()
    try:
        await bus.reset()
        unit_hashes = []
        mism = []
        for i in range(256):
            key = bytes(range(i))
            seed = 256 - i
            # C 的 key[] 在这一步是 {0..i, 0, 0, ...}：末字里第 i 个字节是 i，其余为 0
            pad = bytes([i & 0xFF]) + bytes(7)
            await bus.load(key, seed, pad=pad)
            await bus.write(CONTROL, START)
            s = bus.cycle
            st, at = await bus.read(STATUS)
            assert st == BUSY, f"cycle {at}: KAT 键 {i}：START 后紧跟的读 STATUS = {st:#x}，应为 0x1"
            await bus.wait_done(s, i, f"KAT 键 {i}：")
            h, at = await bus.read(HASH)
            assert (h >> 32) == 0, f"cycle {at}: KAT 键 {i}：HASH = {h:#018x}，[63:32] 应为 0"
            unit_hashes.append(h)
            want = murmur3_x86_32(key, seed)
            if h != want:
                mism.append((i, h, want))

        final_key = b"".join(h.to_bytes(4, "little") for h in unit_hashes)
        assert len(final_key) == 1024
        await bus.load(final_key, 0)
        await bus.write(CONTROL, START)
        s = bus.cycle
        st, at = await bus.read(STATUS)
        assert st == BUSY, f"cycle {at}: KAT 最终段：START 后紧跟的读 STATUS = {st:#x}，应为 0x1"
        await bus.wait_done(s, 1024, "KAT 最终段：")
        final, at = await bus.read(HASH)
        first = (f"；第一个与参考模型不同的键 i={mism[0][0]}：单元 {mism[0][1]:#x}，模型 {mism[0][2]:#x}"
                 f"（共 {len(mism)} 个不同）") if mism else "；256 个键的哈希都与参考模型相同"
        assert final == KAT_VALUE, (
            f"cycle {at}: VerificationTest 在单元上得 {final:#018x}，应为 {KAT_VALUE:#010x}"
            f"（SMHasher main.cpp:78）{first}")
        assert not mism, f"最终值对了，但 {len(mism)} 个键的哈希与参考模型不同{first}"
        st, at = await bus.read(STATUS)
        assert st == DONE, f"cycle {at}: KAT 完成后 STATUS = {st:#x}，应为 0x2"
        await bus.expect(COUNT, 257, "KAT 257 段之后 ")
        dut._log.info(f"KAT: 单元上 VerificationTest = {final:#010x}")
        METRICS["verification_value"] = final
    finally:
        bus.stop_clock()
