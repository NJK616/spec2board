"""t08_seq_detect cocotb 自检型测试平台（"1011" · 允许重叠）

顶层 seq_detect，语义见 spec.md。din 在下降沿之后驱动，上升沿之后读
detect（寄存器输出，匹配完成位的下一拍脉冲）。所有等待都有界。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.din.value = 0
    await Timer(1, unit="ns")
    assert dut.detect.value == 0, "复位必须立即清零 detect（异步复位缺失）"
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def run_stream(dut, stream):
    """逐拍驱动输入流并统计 detect 脉冲；顺带检查脉冲宽度。"""
    pulses = 0
    prev = 0
    for bit in list(stream) + [0, 0, 0, 0]:
        dut.din.value = bit
        await RisingEdge(dut.clk)
        d = int(dut.detect.value)
        assert not (d and prev), \
            "detect 应为单周期脉冲，实际保持高（未释放）"
        pulses += d
        prev = d
        await FallingEdge(dut.clk)
    return pulses


@cocotb.test()
async def test_single_match(dut):
    """流 1011：恰一次匹配、单周期脉冲"""
    await setup(dut)
    n = await run_stream(dut, [1, 0, 1, 1])
    assert n == 1, f"应产生 1 个 detect 脉冲，实际 {n}（检查状态转移）"


@cocotb.test()
async def test_overlap_matches(dut):
    """流 1011011：允许重叠，应 2 次匹配"""
    await setup(dut)
    n = await run_stream(dut, [1, 0, 1, 1, 0, 1, 1])
    assert n == 2, f"重叠匹配应计 2 次，实际 {n}（检查重叠状态回退）"


@cocotb.test()
async def test_no_false_match(dut):
    """流 1010100：无完整 1011，零脉冲"""
    await setup(dut)
    n = await run_stream(dut, [1, 0, 1, 0, 1, 0, 0])
    assert n == 0, f"无匹配流不得产生脉冲，实际 {n}（检查状态转移）"


@cocotb.test()
async def test_async_reset_immediate(dut):
    """detect 脉冲期间拉低 rst_n：不等下一个时钟沿就必须清零"""
    await setup(dut)
    for bit in [1, 0, 1, 1]:
        dut.din.value = bit
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
    assert dut.detect.value == 1, "流 1011 后 detect 应脉冲（前置条件）"
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    assert dut.detect.value == 0, "复位必须立即清零 detect（异步复位缺失）"
    dut.rst_n.value = 1