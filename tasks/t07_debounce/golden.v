// t07_debounce — 按键消抖（两级同步 + 稳定计数）
// 规格见 spec.md：连续 STABLE 拍不一致才翻转；回跳清零计数。
module debounce #(
    parameter STABLE = 16
) (
    input  wire clk,
    input  wire rst_n,
    input  wire btn_in,
    output reg  btn_out
);
    reg btn_d1, btn_d2;
    reg [7:0] cnt;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            btn_d1  <= 1'b0;
            btn_d2  <= 1'b0;
            cnt     <= 8'd0;
            btn_out <= 1'b0;
        end else begin
            btn_d1 <= btn_in;
            btn_d2 <= btn_d1;
            if (btn_d2 == btn_out) cnt <= 8'd0;
            else if (cnt == STABLE - 1) begin
                btn_out <= btn_d2;
                cnt     <= 8'd0;
            end else cnt <= cnt + 8'd1;
        end
    end
endmodule