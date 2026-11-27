// t12_arbiter — 4 路固定优先级仲裁器（组合逻辑）
// 规格见 spec.md：req0 最高；grant 独热；grant_valid = |grant。
module arbiter (
    input  wire [3:0] req,
    output reg  [3:0] grant,
    output wire       grant_valid
);
    always @(*) begin
        grant = 4'b0000;
        if (req[0])      grant = 4'b0001;
        else if (req[1]) grant = 4'b0010;
        else if (req[2]) grant = 4'b0100;
        else if (req[3]) grant = 4'b1000;
    end

    assign grant_valid = |grant;
endmodule