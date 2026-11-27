// t10_gray_counter — 4 位格雷码计数器
// 规格见 spec.md：二进制计数自然回绕，组合输出格雷码。
module gray_counter (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       en,
    output wire [3:0] gray
);
    reg [3:0] cnt;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) cnt <= 4'd0;
        else if (en) cnt <= cnt + 4'd1;   // 15→0 自然回绕
    end

    assign gray = cnt ^ (cnt >> 1);
endmodule