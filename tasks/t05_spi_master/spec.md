# t05_spi_master — SPI 主控制器（Mode 0 · MSB first）

## 功能
8 位 SPI 主设备，Mode 0（CPOL=0：sclk 空闲低；CPHA=0：**上升沿采样 miso、
下降沿切换 mosi**）。MSB first。`start` 单周期请求发起一次传输，
结束后 `done` 单周期脉冲，`rx_data` 为收到的字节。

## 端口
| 信号 | 方向 | 位宽 | 说明 |
|---|---|---|---|
| clk | input | 1 | 系统时钟 |
| rst_n | input | 1 | 异步复位，低有效 |
| start | input | 1 | 传输请求（单周期） |
| tx_data | input | 8 | 待发送字节 |
| miso | input | 1 | 主入从出 |
| mosi | output | 1 | 主出从入（MSB first） |
| sclk | output | 1 | SPI 时钟，空闲低 |
| cs_n | output | 1 | 片选，低有效；传输期间保持低 |
| done | output | 1 | 传输完成单周期脉冲 |
| rx_data | output | 8 | 接收字节（MSB first 还原） |

## 参数
- `HALF`：sclk 半周期占的 clk 数，默认 4。

## 时序与语义
1. 复位期间 `cs_n=1`、`sclk=0`、`done=0`。
2. 接受 start 那拍：`cs_n` 拉低、mosi 输出 tx_data[7]。
3. 每个 sclk 上升沿采样 miso 移入接收移位器；下降沿切换 mosi 到下一位。
4. 第 8 个下降沿后收尾：`cs_n` 拉高、`done` 单周期脉冲、`rx_data` 更新。
5. 收尾后回空闲，可立即接受下一次 start（背靠背）。

## 判卷协议
tb_cocotb.py 共 3 个用例：Mode0 双方向位序、cs 帧形+done 脉冲宽度、背靠背。
tb 的 slave 模型在 cs 拉低后驱动 miso 首位，此后每个 sclk 上升沿采完 mosi
立即切换下一位 miso（下一上升沿前建立稳定，错沿采样会收到错位字节）。