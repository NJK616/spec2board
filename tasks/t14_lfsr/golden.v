// t14_lfsr — 8 位 LFSR（taps 8/6/5/4，种子 0x01）
// 规格见 spec.md：fb = q[7]^q[5]^q[4]^q[3]；左移入 fb。
module lfsr (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       en,
    output reg  [7:0] q
);
    wire fb = q[7] ^ q[5] ^ q[4] ^ q[3];

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)  q <= 8'h01;
        else if (en) q <= {q[6:0], fb};
    end
endmodule