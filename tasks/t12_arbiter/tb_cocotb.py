"""t12_arbiter cocotb 自检型测试平台（纯组合，无时钟）

顶层 arbiter，语义见 spec.md。驱动 req 后 Timer 采样组合输出。
"""
import cocotb
from cocotb.triggers import Timer


async def drive(dut, req):
    dut.req.value = req
    await Timer(1, unit="ns")
    return int(dut.grant.value), int(dut.grant_valid.value)


@cocotb.test()
async def test_onehot(dut):
    """全 16 种组合：grant 独热或全 0"""
    for req in range(16):
        g, _ = await drive(dut, req)
        assert g & (g - 1) == 0, \
            f"req={req:04b} 时 grant={g:04b} 不是独热（grant 必须独热）"


@cocotb.test()
async def test_priority(dut):
    """单请求逐位授权；双请求低索引胜出"""
    for i in range(4):
        g, v = await drive(dut, 1 << i)
        assert g == (1 << i) and v == 1, \
            f"单请求 req[{i}] 应独热授权，实际 grant={g:04b}（优先级错）"
    for a, b in [(0, 3), (1, 2), (2, 3), (0, 1)]:
        g, _ = await drive(dut, (1 << a) | (1 << b))
        assert g == (1 << a), \
            f"req={a},{b} 同时请求应授 req[{a}]，实际 grant={g:04b}（优先级错）"


@cocotb.test()
async def test_no_req(dut):
    """req=0：grant 与 grant_valid 均 0"""
    g, v = await drive(dut, 0)
    assert g == 0, f"无请求时 grant 必须为 0，实际 {g:04b}"
    assert v == 0, "无请求时 grant_valid 必须为 0"


@cocotb.test()
async def test_valid_follows(dut):
    """grant_valid 恒等于 |grant"""
    for req in range(16):
        g, v = await drive(dut, req)
        assert v == (1 if g else 0), \
            f"req={req:04b} 时 grant_valid={v} 与 grant={g:04b} 不一致"