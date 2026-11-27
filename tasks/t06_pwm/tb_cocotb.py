"""t06_pwm cocotb 自检型测试平台（周期 256 · 占空比计数判定）

顶层 pwm，语义见 spec.md。采样相位：上升沿之后读 pwm_out（组合输出，
反映该沿更新后的 cnt），连续 512 拍覆盖两个完整周期，与起始相位无关。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.en.value = 0
    dut.duty.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert dut.pwm_out.value == 0, "复位期间 pwm_out 必须为低"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def count_high(dut, cycles):
    high = 0
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        high += int(dut.pwm_out.value)
    return high


@cocotb.test()
async def test_duty_25pct(dut):
    """duty=64：两个周期 512 拍里高电平应恰为 128 拍"""
    await setup(dut)
    dut.duty.value = 64
    dut.en.value = 1
    await FallingEdge(dut.clk)
    high = await count_high(dut, 512)
    assert high == 128, \
        f"duty=64 两周期高电平数应为 128，实际 {high}（检查占空比比较）"


@cocotb.test()
async def test_duty_extremes(dut):
    """duty=0 全低；duty=255 时 256 拍里 255 拍高（周期严格 256）"""
    await setup(dut)
    dut.duty.value = 0
    dut.en.value = 1
    await FallingEdge(dut.clk)
    high = await count_high(dut, 256)
    assert high == 0, f"duty=0 应全低，实际高电平 {high} 拍"
    dut.duty.value = 255
    await FallingEdge(dut.clk)
    high = await count_high(dut, 256)
    assert high == 255, \
        f"duty=255 高电平数应为 255，实际 {high}（检查周期与占空比）"


@cocotb.test()
async def test_en_gating(dut):
    """en=0 时输出恒低；重新使能后恢复波形"""
    await setup(dut)
    dut.duty.value = 200
    dut.en.value = 0
    await FallingEdge(dut.clk)
    high = await count_high(dut, 128)
    assert high == 0, f"en=0 时 pwm_out 必须恒低，实际高电平 {high} 拍（使能未门控）"
    dut.en.value = 1
    await FallingEdge(dut.clk)
    high = await count_high(dut, 256)
    assert high == 200, f"en=1 后 duty=200 高电平数应为 200，实际 {high}"


@cocotb.test()
async def test_polarity_duty1(dut):
    """duty=1：输出应几乎全低（512 拍里 2 拍高），极性不得反"""
    await setup(dut)
    dut.duty.value = 1
    dut.en.value = 1
    await FallingEdge(dut.clk)
    high = await count_high(dut, 512)
    assert high == 2, \
        f"duty=1 输出应几乎全低，实际高电平 {high} 拍（极性接反）"