# t02_fifo：同步 FIFO（16 深 × 8 宽）

本文件是 LLM 生成 RTL 时唯一可见的自然语言规格。

## 端口定义

| 名称  | 方向   | 位宽 | 说明 |
|-------|--------|------|------|
| clk   | input  | 1    | 时钟，所有动作发生在上升沿 |
| rst_n | input  | 1    | 异步低有效复位：清空读写指针与计数 |
| wr_en | input  | 1    | 写使能 |
| wdata | input  | 8    | 写数据 |
| rd_en | input  | 1    | 读使能 |
| rdata | output | 8    | **组合输出**当前队头数据（内部存储中读指针指向的字），无需 rd_en 即可见 |
| full  | output | 1    | 满：count==16 |
| empty | output | 1    | 空：count==0 |
| count | output | 5    | 当前数据量（0..16） |

## 功能要求（读出语义：First-Word Fall-Through）

1. **复位**：rst_n 变低立即清空（与 clk 无关），count=0、empty=1；
2. **写入**：wr_en=1 且"未满（或同拍正在读）"时，clk 上升沿把 wdata 存入队尾，count 加 1；
3. **读出**：rdata 恒等于队头；rd_en=1 且非空时，上升沿弹出队头（读指针前移），count 减 1；
4. **满丢弃**：full=1 且 rd_en=0 时，wr_en=1 的写入被丢弃（指针与 count 不动）；
5. **弹一写一**：full=1 时若同拍 rd_en=1，写入被允许（弹出腾位），count 保持 16；
6. **空忽略**：empty=1 时 rd_en=1 无任何效果；
7. **顺序**：严格先进先出，不丢、不重、不乱序。

## 接口约束

- 模块名必须为 `fifo16x8`，端口名称、方向、位宽与上表一致；
- Verilog-2001 即可，除异步复位外为纯同步逻辑，不得出现锁存器。

## 判卷方式

- 测试平台：`tb_cocotb.py`（cocotb 自检型，3 个用例：顺序填满读空 / 满时丢弃 / 并发读写不丢不重）
- 命令：`python -m core.judge tasks/t02_fifo`
