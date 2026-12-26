// base64_sdp_ram: 简单双口 RAM（一个写口、一个读口，同一个时钟），读口带地址寄存器（同步读）。
// 模块作用域的数组，ramstyle "M20K, no_rw_check"，无复位，读寄存器无条件更新，让 Quartus 17.1 推断成 M20K。
// 同沿读写同一地址时读出不确定（no_rw_check）；base64 顶层保证这种情况的读出不可见（见 notes/design.md）。
module base64_sdp_ram #(
  parameter int AW = 9,
  parameter int DW = 64
) (
  input  logic          clk,
  input  logic          we,
  input  logic [AW-1:0] waddr,
  input  logic [DW-1:0] wdata,
  input  logic [AW-1:0] raddr,
  output logic [DW-1:0] q
);
  (* ramstyle = "M20K, no_rw_check" *) logic [DW-1:0] mem [0:(1<<AW)-1];

  always_ff @(posedge clk) begin
    if (we) mem[waddr] <= wdata;
  end

  always_ff @(posedge clk) begin
    q <= mem[raddr];
  end
endmodule
