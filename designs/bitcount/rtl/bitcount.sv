// bitcount: 64 位位运算单元（softreg shell role）
// 依据 spec/architecture.md §1..§4。
// 寄存器：0 OPERAND(RW) 1 POPCNT 2 CLZ 3 CTZ 4 LOWBIT 5 BREV 6 BSWAP 7 ID 8 WR_COUNT，其他读 0。
// 结果寄存器一级流水（R-2），读延迟恰好 1 拍（R-3），读返回沿前的寄存器值（R-4）。
// 同步低有效复位（R-7..R-9），reg_rvalid = rvalid_q & rst_n。

module bitcount (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

  localparam logic [63:0] ID_VALUE = 64'h0000_0000_4249_5443;  // "BITC"

  localparam logic [17:0] A_OPERAND  = 18'd0;
  localparam logic [17:0] A_POPCNT   = 18'd1;
  localparam logic [17:0] A_CLZ      = 18'd2;
  localparam logic [17:0] A_CTZ      = 18'd3;
  localparam logic [17:0] A_LOWBIT   = 18'd4;
  localparam logic [17:0] A_BREV     = 18'd5;
  localparam logic [17:0] A_BSWAP    = 18'd6;
  localparam logic [17:0] A_ID       = 18'd7;
  localparam logic [17:0] A_WR_COUNT = 18'd8;

  // ------------------------------------------------------------------
  // 状态
  // ------------------------------------------------------------------
  logic [63:0] operand_q;
  logic [63:0] wr_count_q;
  logic [6:0]  popcnt_q;
  logic [6:0]  clz_q;
  logic [6:0]  ctz_q;
  logic [63:0] lowbit_q;
  logic [63:0] brev_q;
  logic [63:0] bswap_q;
  logic [63:0] rdata_q;
  logic        rvalid_q;

  // ------------------------------------------------------------------
  // 组合计算（由沿前的 operand_q）
  // ------------------------------------------------------------------
  logic [63:0] lowbit_c;
  logic [63:0] brev_c;
  logic [63:0] bswap_c;
  logic [63:0] brev_low_c;   // brev(x) 的最低位 1：对应 x 的最高位 1
  logic [6:0]  popcnt_c;
  logic [6:0]  ctz_c;
  logic [6:0]  clz_c;
  logic        zero_c;

  assign zero_c   = (operand_q == 64'd0);
  assign lowbit_c = operand_q & (~operand_q + 64'd1);

  always_comb begin
    for (int i = 0; i < 64; i++) begin
      brev_c[i] = operand_q[63 - i];
    end
    for (int b = 0; b < 8; b++) begin
      bswap_c[8*b +: 8] = operand_q[8*(7-b) +: 8];
    end
  end

  assign brev_low_c = brev_c & (~brev_c + 64'd1);

  // popcount：64 个一位相加
  always_comb begin
    popcnt_c = 7'd0;
    for (int i = 0; i < 64; i++) begin
      popcnt_c = popcnt_c + {6'd0, operand_q[i]};
    end
  end

  // 独热码编码：位 k 置位的位置号 = OR(onehot[i]，i 的第 k 位为 1)
  function automatic logic [5:0] onehot_index(input logic [63:0] oh);
    logic [5:0] idx;
    idx = 6'd0;
    for (int k = 0; k < 6; k++) begin
      for (int i = 0; i < 64; i++) begin
        if (((i >> k) & 1) == 1) idx[k] = idx[k] | oh[i];
      end
    end
    return idx;
  endfunction

  // CTZ = x 最低位 1 的位置；CLZ = brev(x) 最低位 1 的位置；x=0 时都为 64
  assign ctz_c = zero_c ? 7'd64 : {1'b0, onehot_index(lowbit_c)};
  assign clz_c = zero_c ? 7'd64 : {1'b0, onehot_index(brev_low_c)};

  // ------------------------------------------------------------------
  // 写端口、计数、结果流水
  // ------------------------------------------------------------------
  logic wr_operand;
  assign wr_operand = reg_write && (reg_addr == A_OPERAND);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      operand_q  <= 64'd0;
      wr_count_q <= 64'd0;
      popcnt_q   <= 7'd0;
      clz_q      <= 7'd64;
      ctz_q      <= 7'd64;
      lowbit_q   <= 64'd0;
      brev_q     <= 64'd0;
      bswap_q    <= 64'd0;
    end else begin
      if (wr_operand) begin
        operand_q  <= reg_wdata;
        wr_count_q <= wr_count_q + 64'd1;
      end
      popcnt_q <= popcnt_c;
      clz_q    <= clz_c;
      ctz_q    <= ctz_c;
      lowbit_q <= lowbit_c;
      brev_q   <= brev_c;
      bswap_q  <= bswap_c;
    end
  end

  // ------------------------------------------------------------------
  // 读端口：沿 r 采样读，寄存沿前的值，r 与 r+1 之间应答一拍
  // ------------------------------------------------------------------
  logic [63:0] rmux_c;

  always_comb begin
    case (reg_addr)
      A_OPERAND:  rmux_c = operand_q;
      A_POPCNT:   rmux_c = {57'd0, popcnt_q};
      A_CLZ:      rmux_c = {57'd0, clz_q};
      A_CTZ:      rmux_c = {57'd0, ctz_q};
      A_LOWBIT:   rmux_c = lowbit_q;
      A_BREV:     rmux_c = brev_q;
      A_BSWAP:    rmux_c = bswap_q;
      A_ID:       rmux_c = ID_VALUE;
      A_WR_COUNT: rmux_c = wr_count_q;
      default:    rmux_c = 64'd0;
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rvalid_q <= 1'b0;
      rdata_q  <= 64'd0;
    end else begin
      rvalid_q <= reg_read;
      if (reg_read) rdata_q <= rmux_c;
    end
  end

  assign reg_rdata  = rdata_q;
  assign reg_rvalid = rvalid_q & rst_n;

endmodule
