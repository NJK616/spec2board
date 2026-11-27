"""t13_barrel_shift cocotb 自检型测试平台（纯组合，无时钟）

顶层 barrel_shift，语义见 spec.md。参考模型在 tb 内独立实现（掩码法）。
"""
import cocotb
from cocotb.triggers import Timer


def ref(data, shamt, dir_, rot):
    if rot:
        if dir_:
            return ((data >> shamt) | (data << (8 - shamt))) & 0xFF
        return ((data << shamt) | (data >> (8 - shamt))) & 0xFF
    if dir_:
        return (data >> shamt) & 0xFF
    return (data << shamt) & 0xFF


async def drive(dut, data, shamt, dir_, rot):
    dut.data.value = data
    dut.shamt.value = shamt
    dut.dir.value = dir_
    dut.rot.value = rot
    await Timer(1, unit="ns")
    return int(dut.out.value)


@cocotb.test()
async def test_dir(dut):
    """dir=0 左移 / dir=1 右移，极性不得反"""
    for dir_ in (0, 1):
        got = await drive(dut, 0x81, 1, dir_, 0)
        want = ref(0x81, 1, dir_, 0)
        assert got == want, \
            f"dir={dir_} 逻辑移位期望 0x{want:02x}，实际 0x{got:02x}（移位方向极性反）"


@cocotb.test()
async def test_logical(dut):
    """逻辑移位：补 0、移位量准确（含符号位不得算术右移）"""
    for data in (0x81, 0xFF, 0x0F, 0x80):
        for shamt in (1, 3, 7):
            for dir_ in (0, 1):
                got = await drive(dut, data, shamt, dir_, 0)
                want = ref(data, shamt, dir_, 0)
                assert got == want, \
                    f"逻辑移位错：data=0x{data:02x} shamt={shamt} dir={dir_} " \
                    f"期望 0x{want:02x}，实际 0x{got:02x}（检查移位量与补位）"


@cocotb.test()
async def test_rotate(dut):
    """循环移位：移出位回补，不得补 0"""
    for data in (0x81, 0xC3, 0x01):
        for shamt in (1, 2, 7):
            for dir_ in (0, 1):
                got = await drive(dut, data, shamt, dir_, 1)
                want = ref(data, shamt, dir_, 1)
                assert got == want, \
                    f"循环移位错：data=0x{data:02x} shamt={shamt} dir={dir_} " \
                    f"期望 0x{want:02x}，实际 0x{got:02x}（循环回补错）"


@cocotb.test()
async def test_zero_shift(dut):
    """shamt=0：四种模式原样直通"""
    for dir_ in (0, 1):
        for rot in (0, 1):
            got = await drive(dut, 0xA5, 0, dir_, rot)
            assert got == 0xA5, \
                f"shamt=0 应直通 0xa5，实际 0x{got:02x}（移位量差一）"