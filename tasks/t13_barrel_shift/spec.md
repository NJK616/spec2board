# t13_barrel_shift — 8 位桶形移位器（组合 · 逻辑/循环 · 双向）

## 端口定义

| 名称 | 方向 | 位宽 | 说明 |
|-------|------|------|------|
| data | input | 8 | 被移位数据 |
| shamt | input | 3 | 移位量 0~7 |
| dir | input | 1 | 0=左移，1=右移 |
| rot | input | 1 | 0=逻辑移位（补 0），1=循环移位（移出位回补） |
| out | output | 8 | 移位结果（组合输出） |

## 行为规格

1. 逻辑左移 `data << shamt`；逻辑右移 `data >> shamt`（补 0，不得算术右移）。
2. 循环左移 `(data << shamt) | (data >> (8-shamt))`；循环右移对称。
3. shamt=0 时四种模式均原样直通。
4. 纯组合，无时钟端口。

## 判卷协议（tb_cocotb.py 公开）

- test_dir：dir 极性判定（左/右不得反）
- test_logical：逻辑移位补 0 与移位量判定
- test_rotate：循环移位回补判定
- test_zero_shift：shamt=0 直通