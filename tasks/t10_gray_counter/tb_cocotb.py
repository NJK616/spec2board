"""t10_gray_counter cocotb 自检型测试平台（格雷序列逐项比对）

顶层 gray_counter，语义见 spec.md。上升沿后读 gray（组合输出，
反映该沿更新后的 cnt）。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

SEQ = [0, 1, 3, 2, 6, 7, 5, 4, 12, 13, 15, 14, 10, 11, 9, 8]


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.en.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert int(dut.gray.value) == 0, "复位期间 gray 必须为 0"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


@cocotb.test()
async def test_gray_sequence(dut):
    """en=1 连续 16 拍：格雷序列逐项比对"""
    await setup(dut)
    dut.en.value = 1
    for i in range(16):
        want = SEQ[(i + 1) % 16]   # 首拍采样已是第 1 步（cnt=1）
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        got = int(dut.gray.value)
        assert got == want, \
            f"Gray 序列第 {i + 1} 步错：期望 {want}，实际 {got}（Gray 码转换错）"


@cocotb.test()
async def test_en_hold(dut):
    """en=0 保持 8 拍：gray 不得变化"""
    await setup(dut)
    dut.en.value = 1
    for _ in range(5):
        await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    hold = int(dut.gray.value)
    dut.en.value = 0
    for _ in range(8):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        assert int(dut.gray.value) == hold, "en=0 时 gray 必须保持（使能未门控）"


@cocotb.test()
async def test_wrap(dut):
    """第 16 拍必须回绕到 0，不得钳位在 15 的格雷码"""
    await setup(dut)
    dut.en.value = 1
    for _ in range(15):
        await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert int(dut.gray.value) == 0, "16 拍后应回绕到 0（检查回绕是否被钳位）"


@cocotb.test()
async def test_async_reset_immediate(dut):
    """计数中途拉低 rst_n：gray 立即回 0"""
    await setup(dut)
    dut.en.value = 1
    for _ in range(7):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    assert int(dut.gray.value) == 0, "复位必须立即清零 gray（异步复位缺失）"