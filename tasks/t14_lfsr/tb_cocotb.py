"""t14_lfsr cocotb 自检型测试平台（独立参考模型比对）

顶层 lfsr，语义见 spec.md。参考模型用整数位运算独立实现，
不与 DUT 共享表达式写法。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer


def step(s):
    fb = ((s >> 7) ^ (s >> 5) ^ (s >> 4) ^ (s >> 3)) & 1
    return ((s << 1) | fb) & 0xFF


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.en.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert int(dut.q.value) == 0x01, "复位种子错：q 应为 0x01（种子装错）"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


@cocotb.test()
async def test_sequence(dut):
    """en=1 连续 16 步：与参考模型逐步比对"""
    await setup(dut)
    dut.en.value = 1
    s = 0x01
    for i in range(16):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        s = step(s)
        got = int(dut.q.value)
        assert got == s, \
            f"LFSR 序列第 {i} 步错：期望 0x{s:02x}，实际 0x{got:02x}（检查多项式 taps）"


@cocotb.test()
async def test_en_hold(dut):
    """en=0 保持 8 拍"""
    await setup(dut)
    dut.en.value = 1
    for _ in range(5):
        await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    hold = int(dut.q.value)
    dut.en.value = 0
    for _ in range(8):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        assert int(dut.q.value) == hold, "en=0 时 q 必须保持（使能未门控）"


@cocotb.test()
async def test_async_reset_immediate(dut):
    """运行中途拉低 rst_n：立即回种子"""
    await setup(dut)
    dut.en.value = 1
    for _ in range(9):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    got = int(dut.q.value)
    assert got == 0x01, f"复位种子错：期望 0x01，实际 0x{got:02x}（种子装错）"