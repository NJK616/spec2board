# t12_arbiter — 4 路固定优先级仲裁器（组合 · 独热授权）

## 端口定义

| 名称 | 方向 | 位宽 | 说明 |
|-------|------|------|------|
| req | input | 4 | 请求向量，bit0 优先级最高 |
| grant | output | 4 | 授权向量：独热，指向优先级最高的请求位 |
| grant_valid | output | 1 | 有授权时为 1，无请求时为 0 |

## 行为规格

1. 纯组合：req 变化后 grant 立即更新（无时钟端口）。
2. 固定优先级 req[0] > req[1] > req[2] > req[3]。
3. grant 独热：任一时刻至多 1 位为 1；req=0 时 grant=0。
4. `grant_valid = |grant`。

## 判卷协议（tb_cocotb.py 公开）

- test_priority：单请求与双请求组合的优先级判定
- test_onehot：全 16 种 req 组合独热校验
- test_no_req：req=0 时 grant 与 grant_valid 均 0
- test_valid_follows：grant_valid 与 |grant 一致