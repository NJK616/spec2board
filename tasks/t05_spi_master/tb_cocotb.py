"""t05_spi_master cocotb 自检型测试平台（Mode 0 · MSB first）

顶层 spi_master，语义见 spec.md。tb 模拟 mode0 slave：
cs 下降沿后驱动 miso 首位，每个 sclk 上升沿采样 mosi 之后立即切换下一位
miso（保证下一个上升沿前建立稳定，同时让错沿采样暴露）。所有等待都有界。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, First, RisingEdge, Timer

HALF = 4


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.start.value = 0
    dut.tx_data.value = 0
    dut.miso.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert dut.cs_n.value == 1 and dut.sclk.value == 0, \
        "复位期间 cs_n 必须高、sclk 必须低"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def wait_cs_low(dut):
    await First(FallingEdge(dut.cs_n), Timer(200, unit="ns"))
    assert dut.cs_n.value == 0, "请求后 cs_n 未拉低（握手未启动）"


async def transfer(dut, tx, miso_byte):
    """发起一次传输并模拟 slave；返回 mosi 上采到的字节（MSB first）。"""
    assert dut.cs_n.value == 1, "请求前 cs_n 未释放（上一帧未收尾）"
    dut.tx_data.value = tx
    dut.start.value = 1
    await RisingEdge(dut.clk)
    dut.start.value = 0
    await wait_cs_low(dut)
    dut.miso.value = (miso_byte >> 7) & 1
    bits = []
    for k in range(8):
        await RisingEdge(dut.sclk)
        bits.append(int(dut.mosi.value))
        if k < 7:
            dut.miso.value = (miso_byte >> (6 - k)) & 1
        await FallingEdge(dut.sclk)
    got = 0
    for b in bits:
        got = (got << 1) | b
    for _ in range(4 * HALF):
        await RisingEdge(dut.clk)
        if dut.done.value == 1:
            break
    return got


@cocotb.test()
async def test_mode0_msb_first(dut):
    """tx=0x96 / miso=0x3C：双方向位序与 mode0 采样沿都正确"""
    await setup(dut)
    got = await transfer(dut, 0x96, 0x3C)
    assert got == 0x96, \
        f"mosi 应 MSB first 发出 0x96，实际 0x{got:02X}（检查 MSB first 位序）"
    assert dut.done.value == 1, "done 从未脉冲（传输未收尾）"
    assert int(dut.rx_data.value) == 0x3C, \
        f"rx_data 应为 0x3C，实际 0x{int(dut.rx_data.value):02X}（检查 SPI mode 采样沿）"


@cocotb.test()
async def test_cs_frame_and_done_pulse(dut):
    """传输期间 cs_n 保持低；收尾 cs_n 释放且 done 单周期"""
    await setup(dut)
    dut.tx_data.value = 0x55
    dut.start.value = 1
    await RisingEdge(dut.clk)
    dut.start.value = 0
    await wait_cs_low(dut)
    for k in range(8):
        dut.miso.value = 0
        await RisingEdge(dut.sclk)
        await FallingEdge(dut.sclk)
        assert dut.cs_n.value == 0, "传输期间 cs_n 必须保持低"
    for _ in range(4 * HALF):
        await RisingEdge(dut.clk)
        if dut.done.value == 1:
            break
    assert dut.done.value == 1, "done 从未脉冲（传输未收尾）"
    assert dut.cs_n.value == 1, "传输结束 cs_n 未释放"
    await RisingEdge(dut.clk)
    assert dut.done.value == 0, "done 应为单周期脉冲，实际保持高"


@cocotb.test()
async def test_back_to_back(dut):
    """背靠背第二次传输双方向仍正确"""
    await setup(dut)
    g1 = await transfer(dut, 0x96, 0x3C)
    assert g1 == 0x96, f"第一帧 mosi 应为 0x96，实际 0x{g1:02X}"
    g2 = await transfer(dut, 0x0F, 0xF0)
    assert g2 == 0x0F, f"第二帧 mosi 应为 0x0F，实际 0x{g2:02X}"
    assert int(dut.rx_data.value) == 0xF0, \
        f"第二帧 rx_data 应为 0xF0，实际 0x{int(dut.rx_data.value):02X}"