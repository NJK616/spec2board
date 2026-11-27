// t06_pwm — PWM 发生器（周期 256 · 8 位占空比）
// 规格见 spec.md：cnt 自然回绕；pwm_out = en && (cnt < duty)。
module pwm (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       en,
    input  wire [7:0] duty,
    output wire       pwm_out
);
    reg [7:0] cnt;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) cnt <= 8'd0;
        else if (en) cnt <= cnt + 8'd1;   // 周期 256，自然回绕
    end

    assign pwm_out = en && (cnt < duty);
endmodule