// t05_spi_master — SPI 主控制器（Mode 0 · MSB first · 8 位）
// 规格见 spec.md：上升沿采 miso、下降沿切 mosi；第 8 个下降沿后收尾。
module spi_master #(
    parameter HALF = 4
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       start,
    input  wire [7:0] tx_data,
    input  wire       miso,
    output reg        mosi,
    output reg        sclk,
    output reg        cs_n,
    output reg        done,
    output reg  [7:0] rx_data
);
    localparam [1:0] IDLE = 2'd0, RUN = 2'd1, FIN = 2'd2;
    reg [1:0] state;
    reg [7:0] ph;
    reg [2:0] bitcnt;
    reg [7:0] tx_sh, rx_sh;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state   <= IDLE;
            ph      <= 8'd0;
            bitcnt  <= 3'd0;
            tx_sh   <= 8'd0;
            rx_sh   <= 8'd0;
            mosi    <= 1'b0;
            sclk    <= 1'b0;
            cs_n    <= 1'b1;
            done    <= 1'b0;
            rx_data <= 8'd0;
        end else begin
            done <= 1'b0;                  // 默认单周期脉冲
            case (state)
                IDLE: begin
                    if (start) begin
                        state  <= RUN;
                        cs_n   <= 1'b0;
                        tx_sh  <= tx_data;
                        mosi   <= tx_data[7];   // MSB first
                        bitcnt <= 3'd0;
                        ph     <= 8'd0;
                        sclk   <= 1'b0;
                    end
                end
                RUN: begin
                    if (ph == HALF - 1) begin
                        sclk  <= 1'b1;           // 上升沿：采样 miso（mode 0）
                        rx_sh <= {rx_sh[6:0], miso};
                        ph    <= ph + 8'd1;
                    end else if (ph == 2 * HALF - 1) begin
                        sclk <= 1'b0;            // 下降沿：切换下一位 mosi
                        ph   <= 8'd0;
                        if (bitcnt == 3'd7) begin
                            state <= FIN;
                        end else begin
                            bitcnt <= bitcnt + 3'd1;
                            tx_sh  <= {tx_sh[6:0], 1'b0};
                            mosi   <= tx_sh[6];
                        end
                    end else begin
                        ph <= ph + 8'd1;
                    end
                end
                FIN: begin
                    cs_n    <= 1'b1;
                    done    <= 1'b1;
                    rx_data <= rx_sh;
                    state   <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule