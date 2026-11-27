"""t03_uart_tx cocotb 自检型测试平台（8N1 · LSB first · 50MHz/115200）

顶层 uart_tx，帧格式与语义见 spec.md。相位约定与 t01 相同：
setup 结束停在下降沿之后；tx_start 驱动一拍，接受沿后的位中点采样。
所有等待都有界，不会卡死仿真。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

CLK_HZ = 50_000_000
BAUD = 115_200
BIT_CLKS = CLK_HZ // BAUD  # 434


async def setup(dut):
    """上电 + 复位；结束时相位停在下降沿之后。"""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())  # 50 MHz
    dut.rst_n.value = 0
    dut.tx_start.value = 0
    dut.tx_data.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert dut.tx.value == 1, "复位期间 tx 必须为高（空闲态）"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def send(dut, data):
    """tx_start 打一拍请求发送；调用时相位停在下降沿之后。"""
    dut.tx_start.value = 1
    dut.tx_data.value = data
    await RisingEdge(dut.clk)   # 发送器在此沿接受请求
    dut.tx_start.value = 0
    await FallingEdge(dut.clk)  # 回到下降沿之后的相位


async def wait_start_bit(dut):
    """等待起始位下降沿（tx 1→0），有界等待防死循环。"""
    for _ in range(200):  # 200 * 434 周期足够覆盖一帧
        await RisingEdge(dut.clk)
        if dut.tx.value == 0:
            return
    raise AssertionError("超时：未检测到起始位（tx 一直为高）")


async def capture_frame(dut, expect):
    """从起始位开始按位中点采样整帧，校验 8N1 与 LSB first。"""
    await wait_start_bit(dut)
    for _ in range(BIT_CLKS // 2):  # 推进到起始位中点
        await RisingEdge(dut.clk)
    assert dut.tx.value == 0, "起始位中点必须为低"
    bits = []
    for _ in range(8):
        for _ in range(BIT_CLKS):  # 推进到每个数据位中点
            await RisingEdge(dut.clk)
        bits.append(int(dut.tx.value))
    for _ in range(BIT_CLKS):  # 停止位中点
        await RisingEdge(dut.clk)
    assert dut.tx.value == 1, "停止位必须为高（8N1 无校验位）"
    got = 0
    for k in range(8):
        got |= bits[k] << k  # LSB first 还原
    assert got == expect, \
        f"帧数据应为 0x{expect:02X}，实际 0x{got:02X}（采样位序 {bits}，检查 LSB first 与起始/停止位）"


@cocotb.test()
async def test_frame_format_lsb_first(dut):
    """发 0x55：起始 0、数据 LSB first 交替、停止 1"""
    await setup(dut)
    await send(dut, 0x55)
    await capture_frame(dut, 0x55)
    # 帧发完后回空闲
    for _ in range(BIT_CLKS // 2):
        await RisingEdge(dut.clk)
    assert dut.tx.value == 1, "帧结束后 tx 必须回到空闲高电平"


@cocotb.test()
async def test_bit_width_accumulated(dut):
    """发 0x00：低电平连续持续 9 个位宽（起始+8 数据位），验证分频精度"""
    await setup(dut)
    await send(dut, 0x00)
    await wait_start_bit(dut)
    low = 0
    while dut.tx.value == 0 and low < 9 * BIT_CLKS + 8:  # 有界
        low += 1
        await RisingEdge(dut.clk)
    expect = 9 * BIT_CLKS
    assert abs(low - expect) <= 2, \
        f"0x00 的低电平应持续 {expect} 周期（9 个位宽），实际 {low}（检查波特率分频）"


@cocotb.test()
async def test_back_to_back_and_busy(dut):
    """busy 期间 start 被忽略；随后背靠背第二帧正确"""
    await setup(dut)
    await send(dut, 0x55)
    assert dut.busy.value == 1, "接受 start 后 busy 必须立即拉高"
    # busy 期间再发一次请求（0xA3）——必须被忽略
    dut.tx_start.value = 1
    dut.tx_data.value = 0xA3
    await RisingEdge(dut.clk)
    dut.tx_start.value = 0
    await FallingEdge(dut.clk)
    await capture_frame(dut, 0x55)  # 只应发出 0x55
    # 等 busy 拉低（停止位收尾，最多 1 个位宽）
    for _ in range(BIT_CLKS):
        await RisingEdge(dut.clk)
        if dut.busy.value == 0:
            break
    assert dut.busy.value == 0, "停止位结束后 busy 必须拉低"
    # 停止位后不得偷发第二帧（被忽略的请求不应产生新起始位）
    for _ in range(20):
        await RisingEdge(dut.clk)
        assert dut.tx.value == 1, "busy 期间重复请求被错误接受（多发了一帧）"
    # 正式发第二帧
    await send(dut, 0xA3)
    await capture_frame(dut, 0xA3)
