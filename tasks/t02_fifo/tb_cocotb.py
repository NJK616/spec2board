"""t02_fifo cocotb 自检型测试平台（FWFT 同步 FIFO 16 深 × 8 宽）

顶层 fifo16x8，端口与语义见 spec.md。相位约定与 t01 相同：
setup 结束停在下降沿之后；驱动写在下降沿、状态采样也在下降沿
（此时刚过去的上升沿已生效，建立/保持天然满足）。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

DEPTH = 16


async def setup(dut):
    """上电 + 复位；结束时相位停在下降沿之后。"""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.wr_en.value = 0
    dut.rd_en.value = 0
    dut.wdata.value = 0
    await FallingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert int(dut.count.value) == 0, f"复位期间 count 必须为 0，实际 {int(dut.count.value)}"
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def write_one(dut, val):
    """驱动一拍写（wr_en 打一拍），写完后 wr_en 归零。"""
    dut.wr_en.value = 1
    dut.wdata.value = val
    await FallingEdge(dut.clk)  # 已过上升沿，写入生效
    dut.wr_en.value = 0


async def read_one(dut):
    """弹出当前队头并返回其值（弹出前 rdata 即队头）。"""
    got = int(dut.rdata.value)
    dut.rd_en.value = 1
    await FallingEdge(dut.clk)
    dut.rd_en.value = 0
    return got


@cocotb.test()
async def test_fill_drain_in_order(dut):
    """空读忽略 → 写满 16 个 → 依序读空，严格先进先出"""
    await setup(dut)
    assert dut.empty.value == 1, "复位后 empty 必须为 1"
    assert dut.full.value == 0, "复位后 full 必须为 0"
    # 空读必须被忽略
    dut.rd_en.value = 1
    await FallingEdge(dut.clk)
    dut.rd_en.value = 0
    assert int(dut.count.value) == 0, "空读不得消耗任何数据"
    # 依次写入 1..16
    for i in range(DEPTH):
        await write_one(dut, i + 1)
        assert int(dut.count.value) == i + 1, f"写第 {i+1} 个后 count 应为 {i+1}，实际 {int(dut.count.value)}"
    assert dut.full.value == 1, "写满 16 个后 full 必须为 1"
    # 依序读出
    for i in range(DEPTH):
        got = await read_one(dut)
        assert got == i + 1, f"第 {i} 个读出应为 {i+1}，实际 {got}（顺序错乱）"
        assert int(dut.count.value) == DEPTH - i - 1, "读出后 count 未减 1"
    assert dut.empty.value == 1, "读空后 empty 必须为 1"


@cocotb.test()
async def test_full_discards_write(dut):
    """满时（不读）继续写必须被丢弃，原数据不丢不乱"""
    await setup(dut)
    for i in range(DEPTH):
        await write_one(dut, 0x40 + i)
    assert dut.full.value == 1
    for i in range(3):
        await write_one(dut, 0xAD + i)  # 脏数据
        assert int(dut.count.value) == DEPTH, \
            f"满时第 {i+1} 次写入必须被丢弃，count 应保持 {DEPTH}"
    assert dut.full.value == 1
    for i in range(DEPTH):
        got = await read_one(dut)
        assert got == 0x40 + i, \
            f"脏数据混入队列：第 {i} 个应为 0x{0x40+i:02X}，实际 0x{got:02X}"


@cocotb.test()
async def test_concurrent_rw_no_loss(dut):
    """满时并发读写：弹一写一 count 守恒；总读走序 = 原序 + 新写序，不丢不重"""
    await setup(dut)
    for i in range(DEPTH):
        await write_one(dut, i)  # 队列 0..15，写满
    # 满状态下并发读写 8 拍：同时写 100..107
    dut.wr_en.value = 1
    dut.rd_en.value = 1
    drained = []
    for i in range(8):
        drained.append(int(dut.rdata.value))  # 当前队头，本沿即将被弹出
        dut.wdata.value = 100 + i
        await FallingEdge(dut.clk)  # 上升沿：弹出队头 + 写入新数据
        assert int(dut.count.value) == DEPTH, \
            f"满时弹一写一 count 应守恒 {DEPTH}，实际 {int(dut.count.value)}"
    dut.wr_en.value = 0
    dut.rd_en.value = 0
    assert drained == list(range(8)), \
        f"并发段弹出的应为 0..7，实际 {drained}"
    # 剩余队列依序读出：8..15, 100..107（新写入的数据在队尾）
    expect = list(range(8, DEPTH)) + [100 + i for i in range(8)]
    for i, v in enumerate(expect):
        got = await read_one(dut)
        assert got == v, \
            f"并发读写后第 {i} 个应为 {v}，实际 {got}（丢数据/重复/乱序）"
    assert dut.empty.value == 1, "全部读出后 empty 必须为 1"
