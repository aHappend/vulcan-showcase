// spi_fifo - 16 项 x 32 位同步 FIFO，首字直通（show-ahead）
//
// 照 IP 库 vulcan_spi_master 的 vulcan_spi_master_fifo / _ram_mlab 改写（ip:vulcan/ip/spi_master/rtl/vulcan_spi_master.sv）：
// MLAB 简单双口 RAM，寄存读，读地址用下一读指针 rp_n；同一沿写入正被读的那一项时由旁路寄存器给出队首
// （队首从不依赖 RAM 的读写冲突行为）。复位改为 rst_n 低有效，去掉清空口。
// 在沿 w 压入（FIFO 原为空）时，周期 [w, w+1) 起 head 就是新字、cnt=1。
// push 只在 cnt < 16 时给出、pop 只在 cnt > 0 时给出（由调用方保证）。
module spi_fifo (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        push,
  input  logic [31:0] din,
  input  logic        pop,
  output logic [4:0]  cnt,
  output logic [31:0] head
);
  logic [3:0]  rp, wp;
  logic [4:0]  n;
  logic        byp;
  logic [31:0] byd;
  logic [31:0] q;
  wire  [3:0]  rp_n = rp + {3'd0, pop};

  (* ramstyle = "MLAB, no_rw_check" *) logic [31:0] mem [16];
  always_ff @(posedge clk) begin
    if (push) mem[wp] <= din;
    q <= mem[rp_n];
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rp <= 4'd0; wp <= 4'd0; n <= 5'd0; byp <= 1'b0; byd <= 32'd0;
    end else begin
      rp  <= rp_n;
      wp  <= wp + {3'd0, push};
      n   <= n + {4'd0, push} - {4'd0, pop};
      byp <= push && (wp == rp_n);
      byd <= din;
    end
  end

  assign cnt  = n;
  assign head = byp ? byd : q;
endmodule
