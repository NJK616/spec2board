// t09_edge_detect — 边沿检测器（升/降沿单周期脉冲）
// 规格见 spec.md：d1 打拍；rise/fall 组合输出且复位期间强制 0。
module edge_detect (
    input  wire clk,
    input  wire rst_n,
    input  wire sig_in,
    output wire rise,
    output wire fall
);
    reg d1;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) d1 <= 1'b0;
        else        d1 <= sig_in;
    end

    assign rise = rst_n & sig_in & ~d1;
    assign fall = rst_n & ~sig_in & d1;
endmodule