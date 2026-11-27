// t11_clk_div — 4 分频 50% 占空比
// 规格见 spec.md：cnt 奇数拍翻转 out_r，周期 4 拍。
module clk_div (
    input  wire clk,
    input  wire rst_n,
    input  wire en,
    output wire clk_out
);
    reg [1:0] cnt;
    reg       out_r;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cnt   <= 2'd0;
            out_r <= 1'b0;
        end else if (en) begin
            cnt <= cnt + 2'd1;
            if (cnt[0] == 1'b1) out_r <= ~out_r;
        end
    end

    assign clk_out = out_r;
endmodule