"""t15_seg7 cocotb 自检型测试平台（纯组合，无时钟）

顶层 seg7，语义见 spec.md。真值表在 tb 内独立列出。
"""
import cocotb
from cocotb.triggers import Timer

TABLE = [0x40, 0x79, 0x24, 0x30, 0x19, 0x12, 0x02, 0x78,
         0x00, 0x10, 0x08, 0x03, 0x46, 0x21, 0x06, 0x0E]


@cocotb.test()
async def test_digits(dut):
    """0~F 十六个数字真值表逐项比对"""
    for h, want in enumerate(TABLE):
        dut.hex.value = h
        await Timer(1, unit="ns")
        got = int(dut.seg.value)
        assert got == want, \
            f"段码真值表错：hex={h:x} 期望 0x{want:02x}，实际 0x{got:02x}（译码真值表错）"


@cocotb.test()
async def test_polarity(dut):
    """hex=0：共阳低有效应为 0x40，极性不得反"""
    dut.hex.value = 0
    await Timer(1, unit="ns")
    got = int(dut.seg.value)
    assert got == 0x40, \
        f"hex=0 段码应 0x40（低有效），实际 0x{got:02x}（段码极性反）"