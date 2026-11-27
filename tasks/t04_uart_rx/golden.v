// t04_uart_rx — UART 接收器（8N1 · LSB first · 波特率参数化）
// 规格见 spec.md：起始位中点复核防毛刺；停止位为低的坏帧丢弃。
module uart_rx #(
    parameter BIT_CLKS = 434
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       rx,
    output reg        data_valid,
    output reg  [7:0] data
);
    localparam [1:0] IDLE = 2'd0, START = 2'd1, DATA = 2'd2, STOP = 2'd3;
    reg [1:0]  state;
    reg [15:0] cnt;
    reg [2:0]  idx;
    reg [7:0]  sh;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state      <= IDLE;
            cnt        <= 16'd0;
            idx        <= 3'd0;
            sh         <= 8'd0;
            data       <= 8'd0;
            data_valid <= 1'b0;
        end else begin
            data_valid <= 1'b0;              // 默认单周期脉冲
            case (state)
                IDLE: begin
                    if (rx == 1'b0) begin    // 起始位下降沿
                        state <= START;
                        cnt   <= 16'd0;
                    end
                end
                START: begin
                    if (cnt == BIT_CLKS / 2 - 1) begin
                        cnt <= 16'd0;
                        if (rx == 1'b0) begin  // 中点仍低 = 真起始
                            state <= DATA;
                            idx   <= 3'd0;
                        end else begin
                            state <= IDLE;     // 毛刺，丢弃
                        end
                    end else cnt <= cnt + 16'd1;
                end
                DATA: begin
                    if (cnt == BIT_CLKS - 1) begin
                        cnt     <= 16'd0;
                        sh[idx] <= rx;         // LSB first：按索引存位
                        if (idx == 3'd7) state <= STOP;
                        else idx <= idx + 3'd1;
                    end else cnt <= cnt + 16'd1;
                end
                STOP: begin
                    if (cnt == BIT_CLKS - 1) begin
                        cnt   <= 16'd0;
                        state <= IDLE;
                        if (rx == 1'b1) begin  // 停止位必须为高
                            data       <= sh;
                            data_valid <= 1'b1;
                        end
                    end else cnt <= cnt + 16'd1;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule