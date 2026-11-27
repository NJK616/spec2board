"""t07_debounce cocotb 自检型测试平台（毛刺拒收 + 延迟窗口）

顶层 debounce，语义见 spec.md。btn_in 在下降沿之后驱动；
所有等待都有界。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

STABLE = 16


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_n.value = 0
    dut.btn_in.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert dut.btn_out.value == 0, "复位期间 btn_out 必须为 0"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def hold(dut, level, cycles, expect_out=None, msg=""):
    """驱动 btn_in 并保持 cycles 拍；可选逐拍检查 btn_out。"""
    dut.btn_in.value = level
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        if expect_out is not None:
            assert dut.btn_out.value == expect_out, msg
    await FallingEdge(dut.clk)


async def wait_out(dut, level, limit=100):
    for n in range(limit):
        await RisingEdge(dut.clk)
        if dut.btn_out.value == level:
            return n + 1
    raise AssertionError(f"超时：btn_out 从未变为 {level}")


@cocotb.test()
async def test_glitch_rejected(dut):
    """4 个 5 拍毛刺不得改变 btn_out（累计 20 拍 > STABLE，回跳不清零必炸）"""
    await setup(dut)
    for _ in range(4):
        await hold(dut, 1, 5, expect_out=0,
                   msg="毛刺改变了 btn_out（消抖缺失或阈值过短）")
        await hold(dut, 0, 8, expect_out=0,
                   msg="毛刺改变了 btn_out（消抖缺失或阈值过短）")


@cocotb.test()
async def test_press_latency(dut):
    """持续按下后 btn_out 应在 STABLE+2 拍左右跟随（延迟窗口）"""
    await setup(dut)
    dut.btn_in.value = 1
    lat = await wait_out(dut, 1)
    assert STABLE - 2 <= lat <= STABLE + 4, \
        f"消抖延迟应约 {STABLE} 拍（含同步链），实际 {lat} 拍（检查消抖阈值）"
    await hold(dut, 1, 20, expect_out=1, msg="稳定按下后 btn_out 不得回跳")


@cocotb.test()
async def test_release_with_glitch(dut):
    """释放过程中的短回跳不得把 btn_out 抬回 1"""
    await setup(dut)
    dut.btn_in.value = 1
    await wait_out(dut, 1)
    await hold(dut, 0, 3)
    await hold(dut, 1, 3, expect_out=1,
               msg="释放期回跳把 btn_out 抬回（计数未清零）")
    await hold(dut, 0, 5)
    await hold(dut, 1, 3, expect_out=1,
               msg="释放期回跳把 btn_out 抬回（计数未清零）")
    dut.btn_in.value = 0
    lat = await wait_out(dut, 0)
    assert lat <= STABLE + 4, f"释放消抖延迟过大：{lat} 拍"