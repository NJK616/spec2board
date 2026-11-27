# t11_clk_div — 偶数分频器（4 分频 · 50% 占空比 · 使能门控）

## 端口定义

| 名称 | 方向 | 位宽 | 说明 |
|-------|------|------|------|
| clk | input | 1 | 输入时钟 |
| rst_n | input | 1 | 异步低有效复位：计数与输出清零 |
| en | input | 1 | 使能：en=0 时输出冻结 |
| clk_out | output | 1 | 4 分频输出：周期 4 个 clk，占空比 50% |

## 行为规格

1. 2 位自由计数 cnt：en=1 时每拍 +1，自然回绕。
2. cnt 为奇数的那拍翻转输出寄存器 → 输出周期 4 拍、高低各 2 拍。
3. en=0 期间 clk_out 保持当前电平（冻结，不是清零）。
4. 复位期间 clk_out 立即为 0（异步复位）。

## 判卷协议（tb_cocotb.py 公开）

- test_period_and_duty：32 拍高电平恰 16 拍、上升沿间隔恰 4 拍
- test_en_freeze：en=0 输出冻结
- test_async_reset_immediate：复位立即拉低输出