// t13_barrel_shift — 8 位桶形移位器（组合逻辑）
// 规格见 spec.md：逻辑补 0 / 循环回补；shamt=0 直通。
module barrel_shift (
    input  wire [7:0] data,
    input  wire [2:0] shamt,
    input  wire       dir,
    input  wire       rot,
    output wire [7:0] out
);
    wire [7:0] shl = data << shamt;
    wire [7:0] shr = data >> shamt;
    wire [7:0] rol = (data << shamt) | (data >> (8 - shamt));
    wire [7:0] ror = (data >> shamt) | (data << (8 - shamt));

    assign out = dir ? (rot ? ror : shr) : (rot ? rol : shl);
endmodule