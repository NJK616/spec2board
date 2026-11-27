# t14_lfsr — 8 位 LFSR（多项式 x⁸+x⁶+x⁵+x⁴+1 · 种子 0x01）

## 端口定义

| 名称 | 方向 | 位宽 | 说明 |
|-------|------|------|------|
| clk | input | 1 | 时钟，上升沿动作 |
| rst_n | input | 1 | 异步低有效复位：装入种子 0x01 |
| en | input | 1 | 使能：en=0 时状态保持 |
| q | output | 8 | 当前 LFSR 状态 |

## 行为规格

1. 反馈位 `fb = q[7] ^ q[5] ^ q[4] ^ q[3]`（ taps 8/6/5/4 ）。
2. en=1 时每拍左移：`q <= {q[6:0], fb}`。
3. 复位装种子 0x01（非零，否则锁死在全 0）。
4. en=0 期间 q 保持。

## 判卷协议（tb_cocotb.py 公开）

- test_sequence：16 步序列与 tb 内独立参考模型比对
- test_en_hold：en=0 保持
- test_async_reset_immediate：复位立即回种子 0x01