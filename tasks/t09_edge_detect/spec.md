# t09_edge_detect — 边沿检测器（升/降沿单周期脉冲）

## 端口定义

| 名称 | 方向 | 位宽 | 说明 |
|-------|------|------|------|
| clk | input | 1 | 时钟，所有动作发生在上升沿 |
| rst_n | input | 1 | 异步低有效复位：清空打拍寄存器与输出 |
| sig_in | input | 1 | 被检测输入（与 clk 同域） |
| rise | output | 1 | 上升沿脉冲：sig_in 由 0 变 1 后持续一个时钟周期 |
| fall | output | 1 | 下降沿脉冲：sig_in 由 1 变 0 后持续一个时钟周期 |

## 行为规格

1. 内部用一级寄存器 d1 打拍 sig_in；`rise = sig_in & ~d1`、`fall = ~sig_in & d1`（组合输出）。
2. 脉冲宽度严格一个时钟周期：输入保持电平期间不得再出脉冲。
3. 复位期间 rise/fall 必须立即为 0（异步复位，与 clk 无关）。
4. 无使能端口；复位释放后立刻开始检测。

## 判卷协议（tb_cocotb.py 公开）

- test_rise_one_cycle：升沿后 rise 恰高一个周期
- test_fall_one_cycle：降沿后 fall 恰高一个周期
- test_no_false_edge：电平保持期间无新脉冲
- test_async_reset_immediate：复位拉低立即清零两输出，释放后重新检出边沿