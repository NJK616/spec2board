// t01_counter4 golden 参考实现（手写）
// 规格见 tasks/t01_counter4/spec.md
module counter4 (
    input  wire       clk,
    input  wire       rst_n,   // 异步低有效复位
    input  wire       en,
    output reg  [3:0] count
);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            count <= 4'd0;
        else if (en)
            count <= count + 4'd1;  // 4 位自然溢出，15→0 回绕
    end

endmodule
