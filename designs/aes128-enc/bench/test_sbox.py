"""Builder's unit bench: aes128_sbox against the table built from the definition, all 256 inputs."""
import cocotb
from cocotb.triggers import Timer

from ref_aes import SBOX

TOP = "aes128_sbox"


@cocotb.test()
async def test_sbox_exhaustive(dut):
    for x in range(256):
        dut.x.value = x
        await Timer(1, "ns")
        assert int(dut.y.value) == SBOX[x], (hex(x), hex(int(dut.y.value)), hex(SBOX[x]))
