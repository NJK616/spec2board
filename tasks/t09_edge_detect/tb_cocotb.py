"""t09_edge_detect cocotb 自检型测试平台（单周期脉冲判定）

顶层 edge_detect，语义见 spec.md。脉冲是组合输出：在下降沿驱动 sig_in 后
立即采样可见脉冲，下一个上升沿打拍后脉冲必须消失。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.sig_in.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


@cocotb.test()
async def test_rise_one_cycle(dut):
    """sig_in 0→1：rise 恰高一个周期，之后回 0"""
    await setup(dut)
    dut.sig_in.value = 1
    await Timer(1, unit="ns")
    assert int(dut.rise.value) == 1, "上升沿未检出（rise 恒 0，检查极性/方向）"
    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert int(dut.rise.value) == 0, "rise 应为单周期脉冲，实际打拍后仍高（脉冲未清）"
    for _ in range(4):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        assert int(dut.rise.value) == 0, "电平保持期间 rise 不得再出脉冲"


@cocotb.test()
async def test_fall_one_cycle(dut):
    """sig_in 1→0：fall 恰高一个周期，之后回 0"""
    await setup(dut)
    dut.sig_in.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.sig_in.value = 0
    await Timer(1, unit="ns")
    assert int(dut.fall.value) == 1, "下降沿未检出（fall 恒 0）"
    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert int(dut.fall.value) == 0, "fall 应为单周期脉冲，实际打拍后仍高（脉冲未清）"


@cocotb.test()
async def test_no_false_edge(dut):
    """电平保持 8 拍：除首次边沿外不得有任何脉冲"""
    await setup(dut)
    dut.sig_in.value = 1
    await RisingEdge(dut.clk)
    n = 0
    for _ in range(8):
        await FallingEdge(dut.clk)
        await Timer(1, unit="ns")
        n += int(dut.rise.value) + int(dut.fall.value)
        await RisingEdge(dut.clk)
    assert n == 0, f"电平保持期间出现 {n} 个假脉冲（打拍寄存器缺失或接错）"


@cocotb.test()
async def test_async_reset_immediate(dut):
    """高电平期间拉低 rst_n：两输出必须立即清零"""
    await setup(dut)
    dut.sig_in.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    assert int(dut.rise.value) == 0 and int(dut.fall.value) == 0, \
        "复位必须立即清零边沿输出（异步复位缺失）"
    dut.rst_n.value = 1
    await Timer(1, unit="ns")
    assert int(dut.rise.value) == 1, \
        "复位必须清打拍寄存器：释放后应重新检出上升沿（异步复位缺失）"