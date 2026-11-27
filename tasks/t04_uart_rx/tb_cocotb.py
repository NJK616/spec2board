"""t04_uart_rx cocotb 自检型测试平台（8N1 · LSB first · 50MHz/115200）

顶层 uart_rx，帧格式与语义见 spec.md。相位约定与 t03 相同：
rx 在下降沿之后驱动，DUT 在上升沿采样；所有等待都有界。
data_valid 脉冲落在停止位中点（send_frame 返回之前），故用并发任务捕捉。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge
from cocotb.utils import get_sim_time

CLK_HZ = 50_000_000
BAUD = 115_200
BIT_CLKS = CLK_HZ // BAUD  # 434


async def setup(dut):
    """上电 + 复位；结束时相位停在下降沿之后。"""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.rx.value = 1
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert dut.data_valid.value == 0, "复位期间不得有 data_valid 脉冲"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def send_bit(dut, level, clks):
    """rx 驱动一个位宽；调用与返回时相位都停在下降沿之后。"""
    dut.rx.value = level
    for _ in range(clks):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)


async def send_frame(dut, byte, stop=1):
    await send_bit(dut, 0, BIT_CLKS)                    # 起始位
    for k in range(8):
        await send_bit(dut, (byte >> k) & 1, BIT_CLKS)  # LSB first
    await send_bit(dut, stop, BIT_CLKS)                 # 停止位


async def wait_valid(dut, limit=15 * BIT_CLKS):
    """并发捕捉 data_valid 脉冲，返回脉冲时刻（ns）。"""
    for _ in range(limit):
        await RisingEdge(dut.clk)
        if dut.data_valid.value == 1:
            return get_sim_time(unit="ns")
    raise AssertionError("超时：data_valid 从未脉冲（帧没被接收）")


async def watch_no_valid(dut, cycles, msg):
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        assert dut.data_valid.value == 0, msg


@cocotb.test()
async def test_frame_lsb_first_and_pulse(dut):
    """收 0x55：数据正确且 data_valid 为单周期脉冲"""
    await setup(dut)
    vt = cocotb.start_soon(wait_valid(dut))
    await send_frame(dut, 0x55)
    await vt
    assert int(dut.data.value) == 0x55, \
        f"接收数据应为 0x55，实际 0x{int(dut.data.value):02X}（检查 LSB first 位序）"
    await RisingEdge(dut.clk)
    assert dut.data_valid.value == 0, \
        "data_valid 应为单周期脉冲，实际保持高电平（未释放）"


@cocotb.test()
async def test_back_to_back(dut):
    """背靠背第二帧 0xA3 也正确"""
    await setup(dut)
    vt = cocotb.start_soon(wait_valid(dut))
    await send_frame(dut, 0x55)
    await vt
    vt = cocotb.start_soon(wait_valid(dut))
    await send_frame(dut, 0xA3)
    await vt
    assert int(dut.data.value) == 0xA3, \
        f"第二帧应为 0xA3，实际 0x{int(dut.data.value):02X}"


@cocotb.test()
async def test_glitch_rejected(dut):
    """rx 短低毛刺（<半位宽）不得被当起始位"""
    await setup(dut)
    watch = cocotb.start_soon(watch_no_valid(
        dut, 10 * BIT_CLKS, "毛刺被误收为帧（起始位中点复核缺失）"))
    await send_bit(dut, 0, 10)
    await send_bit(dut, 1, BIT_CLKS)
    await watch
    vt = cocotb.start_soon(wait_valid(dut))
    await send_frame(dut, 0x3C)
    await vt
    assert int(dut.data.value) == 0x3C, \
        f"接收数据应为 0x3C，实际 0x{int(dut.data.value):02X}"


@cocotb.test()
async def test_bad_stop_no_valid(dut):
    """停止位=0 的坏帧：全程不得产生 data_valid"""
    await setup(dut)
    watch = cocotb.start_soon(watch_no_valid(
        dut, 12 * BIT_CLKS, "停止位=0 的坏帧被误收（停止位检查缺失）"))
    await send_frame(dut, 0x55, stop=0)
    await watch


@cocotb.test()
async def test_frame_duration(dut):
    """整帧接收时长应约 9.5 个位宽（停止位中点判成功），验证分频精度"""
    await setup(dut)
    t0 = get_sim_time(unit="ns")
    vt = cocotb.start_soon(wait_valid(dut))
    await send_frame(dut, 0x00)
    t_pulse = await vt
    got = (t_pulse - t0) / 20 / BIT_CLKS
    assert abs(got - 9.5) <= 0.1, \
        f"整帧接收时长应约 9.5 个位宽，实际 {got:.2f} 个位宽（检查波特率分频）"