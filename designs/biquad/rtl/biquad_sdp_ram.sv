// biquad 的简单双口 RAM（推断 M20K）。
// 简单双口 RAM：模块级数组（不在 generate 循环里，ramstyle 不丢），无复位，
// 寄存读 1 拍（第 t 拍给 raddr，第 t+1 拍 rdata 有效）。
module biquad_sdp_ram #(
  parameter int DW = 16,
  parameter int AW = 10
) (
  input  logic          clk,
  input  logic          we,
  input  logic [AW-1:0] waddr,
  input  logic [DW-1:0] wdata,
  input  logic [AW-1:0] raddr,
  output logic [DW-1:0] rdata
);
  (* ramstyle = "M20K, no_rw_check" *) logic [DW-1:0] mem [0:(1<<AW)-1];

  always_ff @(posedge clk) begin
    if (we) mem[waddr] <= wdata;
    rdata <= mem[raddr];
  end
endmodule
