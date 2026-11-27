"""t11_clk_div cocotb 自检型测试平台（周期/占空比统计判定）

顶层 clk_div，语义见 spec.md。上升沿后采样 clk_out（寄存器输出，
反映该沿更新后的值），32 拍覆盖 8 个输出周期。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.en.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert int(dut.clk_out.value) == 0, "复位期间 clk_out 必须为低"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


@cocotb.test()
async def test_period_and_duty(dut):
    """32 拍：高电平恰 16 拍（50%），输出上升沿间隔恰 4 拍"""
    await setup(dut)
    dut.en.value = 1
    seq = []
    for _ in range(32):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        seq.append(int(dut.clk_out.value))
    high = sum(seq)
    assert high == 16, f"32 拍高电平应 16 拍，实际 {high}（检查占空比）"
    rises = [i for i in range(1, 32) if seq[i] == 1 and seq[i - 1] == 0]
    gaps = [b - a for a, b in zip(rises, rises[1:])]
    assert gaps and all(g == 4 for g in gaps), \
        f"检查周期应为 4 个 clk，实际上升沿间隔 {gaps}"


@cocotb.test()
async def test_en_freeze(dut):
    """en=0：输出冻结 8 拍不变"""
    await setup(dut)
    dut.en.value = 1
    for _ in range(6):
        await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    hold = int(dut.clk_out.value)
    dut.en.value = 0
    for _ in range(8):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        assert int(dut.clk_out.value) == hold, "en=0 时 clk_out 必须冻结（使能未门控）"


@cocotb.test()
async def test_async_reset_immediate(dut):
    """输出为高期间拉低 rst_n：立即清零"""
    await setup(dut)
    dut.en.value = 1
    for _ in range(3):
        await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert int(dut.clk_out.value) == 1
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    assert int(dut.clk_out.value) == 0, "复位必须立即清零 clk_out（异步复位缺失）"