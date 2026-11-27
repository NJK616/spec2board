"""t01_counter4 cocotb 自检型测试平台

顶层 counter4，端口定义见 spec.md。所有用例自检，失败抛 AssertionError，
message 进入 results.xml，作为 core/feedback.py 根因分析的原料。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

CLK_NS = 10  # 100 MHz，本题对时钟频率不敏感


async def setup(dut):
    """上电 + 复位，保证状态已知；结束时相位停在"上升沿之前"。"""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.rst_n.value = 0
    dut.en.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert int(dut.count.value) == 0, f"复位期间 count 必须为 0，实际 {int(dut.count.value)}"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)  # 复位释放后等一拍，对齐到上升沿之前


@cocotb.test()
async def test_async_reset_goes_zero(dut):
    """非时钟沿的异步复位：count 必须立即清 0"""
    await setup(dut)
    dut.en.value = 1
    for _ in range(3):
        await FallingEdge(dut.clk)
    mid = int(dut.count.value)
    assert mid > 0, f"复位前 en=1 应在计数，实际 count={mid}"
    await Timer(3, unit="ns")  # 刻意取非时钟沿时刻拉低
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    assert int(dut.count.value) == 0, \
        f"异步复位必须立即清 0（与 clk 无关），实际 {int(dut.count.value)}"


@cocotb.test()
async def test_count_and_wrap(dut):
    """en=1 正常计数，15→0 回绕"""
    await setup(dut)
    dut.en.value = 1
    for i in range(18):  # 覆盖 0..15 全程 + 回绕后两拍
        await FallingEdge(dut.clk)
        expect = (i + 1) % 16
        got = int(dut.count.value)
        assert got == expect, f"第 {i} 拍：期望 {expect}，实际 {got}"


@cocotb.test()
async def test_hold_when_disabled(dut):
    """en=0 保持原值不计数"""
    await setup(dut)
    dut.en.value = 1
    await FallingEdge(dut.clk)  # count → 1
    dut.en.value = 0
    await FallingEdge(dut.clk)
    await FallingEdge(dut.clk)
    got = int(dut.count.value)
    assert got == 1, f"en=0 应保持 1，实际 {got}"
