// t08_seq_detect — 序列检测器（"1011" · 允许重叠 · 单周期脉冲）
// 规格见 spec.md：S3 遇 1 匹配成功并回 S1（重叠后缀 "1"）。
module seq_detect (
    input  wire clk,
    input  wire rst_n,
    input  wire din,
    output reg  detect
);
    localparam [1:0] S0 = 2'd0, S1 = 2'd1, S2 = 2'd2, S3 = 2'd3;
    reg [1:0] state;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state  <= S0;
            detect <= 1'b0;
        end else begin
            detect <= 1'b0;                  // 默认单周期脉冲
            case (state)
                S0: state <= din ? S1 : S0;
                S1: state <= din ? S1 : S2;  // 前缀 "1"
                S2: state <= din ? S3 : S0;  // 前缀 "10"
                S3: begin                    // 前缀 "101"
                    if (din) begin
                        detect <= 1'b1;      // 匹配 "1011"
                        state  <= S1;        // 重叠：后缀 "1" 仍是前缀
                    end else begin
                        state <= S2;         // "1010" → 前缀 "10"
                    end
                end
                default: state <= S0;
            endcase
        end
    end
endmodule