// t03_uart_tx golden 参考实现（手写）
// 规格见 tasks/t03_uart_tx/spec.md —— 8N1，LSB first，波特率参数化
`timescale 1ns/1ps
module uart_tx #(
    parameter integer CLK_HZ = 50000000,
    parameter integer BAUD   = 115200
) (
    input  wire       clk,
    input  wire       rst_n,    // 异步低有效复位
    input  wire       tx_start,
    input  wire [7:0] tx_data,
    output reg        tx,
    output reg        busy
);

    localparam integer BIT_CLKS = CLK_HZ / BAUD;  // 默认 434

    reg [3:0] bit_cnt;    // 0=起始位, 1..8=数据位, 9=停止位
    reg [8:0] shifter;    // {停止位1, D7..D0}，shifter[0] 先出
    reg [8:0] baud_cnt;   // 位内计数（BIT_CLKS 最大 434，9 位够用）

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            tx       <= 1'b1;
            busy     <= 1'b0;
            bit_cnt  <= 4'd0;
            shifter  <= 9'h1FF;
            baud_cnt <= 9'd0;
        end else if (!busy) begin
            tx <= 1'b1;                 // 空闲恒高
            if (tx_start) begin
                tx       <= 1'b0;       // 立即进入起始位
                shifter  <= {1'b1, tx_data};
                bit_cnt  <= 4'd0;
                baud_cnt <= 9'd0;
                busy     <= 1'b1;
            end
        end else if (baud_cnt == BIT_CLKS - 1) begin
            baud_cnt <= 9'd0;
            if (bit_cnt == 4'd9) begin
                busy <= 1'b0;           // 停止位结束，回空闲
                tx   <= 1'b1;
            end else begin
                bit_cnt  <= bit_cnt + 4'd1;
                tx       <= shifter[0]; // LSB first
                shifter  <= {1'b1, shifter[8:1]};
            end
        end else begin
            baud_cnt <= baud_cnt + 9'd1;
        end
    end

endmodule
