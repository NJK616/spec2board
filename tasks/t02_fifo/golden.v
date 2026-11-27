// t02_fifo golden 参考实现（手写）
// 规格见 tasks/t02_fifo/spec.md —— FWFT 读：rdata 组合输出队头
`timescale 1ns/1ps
module fifo16x8 (
    input  wire       clk,
    input  wire       rst_n,   // 异步低有效复位
    input  wire       wr_en,
    input  wire [7:0] wdata,
    input  wire       rd_en,
    output wire [7:0] rdata,
    output wire       full,
    output wire       empty,
    output reg  [4:0] count
);

    reg [7:0] mem [0:15];
    reg [3:0] wr_ptr, rd_ptr;

    wire do_rd = rd_en && (count != 5'd0);
    wire do_wr = wr_en && (count != 5'd16 || do_rd);  // 满时同拍在读 → 弹一写一

    assign full  = (count == 5'd16);
    assign empty = (count == 5'd0);
    assign rdata = mem[rd_ptr];

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= 4'd0;
            rd_ptr <= 4'd0;
            count  <= 5'd0;
        end else begin
            if (do_wr) begin
                mem[wr_ptr] <= wdata;
                wr_ptr <= wr_ptr + 4'd1;
            end
            if (do_rd)
                rd_ptr <= rd_ptr + 4'd1;
            case ({do_wr, do_rd})
                2'b10:   count <= count + 5'd1;
                2'b01:   count <= count - 5'd1;
                default: count <= count;  // 弹一写一 / 都不动
            endcase
        end
    end

endmodule
