// gray_conv: 64 位二进制<->Gray 码转换 + 32 位 Gray 码计数器，softreg shell 的 role。
// 规格见 spec/architecture.md（寄存器表第 3 节，逐拍规则 R-1..R-8 第 4 节）。
// 单时钟 clk（100 MHz），rst_n 低有效同步复位；读延迟恰好 1 拍，reg_rvalid/reg_rdata 为寄存器输出并按 rst_n 门控。
module gray_conv (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        reg_read,
  input  logic        reg_write,
  input  logic [17:0] reg_addr,
  input  logic [63:0] reg_wdata,
  output logic [63:0] reg_rdata,
  output logic        reg_rvalid
);

  // ---- 寄存器索引（18 位精确译码） ----
  localparam logic [17:0] A_ID        = 18'h00020;
  localparam logic [17:0] A_B2G_IN    = 18'h00030;
  localparam logic [17:0] A_B2G_OUT   = 18'h00031;
  localparam logic [17:0] A_G2B_IN    = 18'h00032;
  localparam logic [17:0] A_G2B_OUT   = 18'h00033;
  localparam logic [17:0] A_CNT_VALUE = 18'h00040;
  localparam logic [17:0] A_CNT_CLEAR = 18'h00041;
  localparam logic [17:0] A_CNT_SET   = 18'h00042;
  localparam logic [17:0] A_CNT_STEP  = 18'h00043;

  localparam logic [63:0] ID_VALUE = 64'h4752_4159_434E_5631; // "GRAYCNV1"

  // ---- Gray 码函数 ----
  function automatic logic [63:0] gray64(input logic [63:0] b);
    gray64 = b ^ (b >> 1);
  endfunction

  // b[63] = g[63]; b[i] = b[i+1] ^ g[i]
  function automatic logic [63:0] bin64(input logic [63:0] g);
    logic [63:0] b;
    b[63] = g[63];
    for (int i = 62; i >= 0; i--) begin
      b[i] = b[i+1] ^ g[i];
    end
    bin64 = b;
  endfunction

  function automatic logic [31:0] gray32(input logic [31:0] b);
    gray32 = b ^ (b >> 1);
  endfunction

  function automatic logic [31:0] bin32(input logic [31:0] g);
    logic [31:0] b;
    b[31] = g[31];
    for (int i = 30; i >= 0; i--) begin
      b[i] = b[i+1] ^ g[i];
    end
    bin32 = b;
  endfunction

  // ---- 状态 ----
  logic [63:0] b2g_in_q;   // B2G_IN
  logic [63:0] g2b_in_q;   // G2B_IN
  logic [31:0] cnt_bin_q;  // 计数器的二进制值 B；对外的 Gray 码值 G = gray32(B)
  logic        rvalid_q;
  logic [63:0] rdata_q;

  // ---- 写（R-1：沿 t 的写在沿 t 生效；R-7：复位沿上清 0、写被忽略） ----
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      b2g_in_q  <= '0;
      g2b_in_q  <= '0;
      cnt_bin_q <= '0;
    end else if (reg_write) begin
      unique case (reg_addr)
        A_B2G_IN:    b2g_in_q  <= reg_wdata;
        A_G2B_IN:    g2b_in_q  <= reg_wdata;
        A_CNT_CLEAR: cnt_bin_q <= '0;
        A_CNT_SET:   cnt_bin_q <= bin32(reg_wdata[31:0]);  // 按 Gray 码装入：G = wdata[31:0]
        A_CNT_STEP:  cnt_bin_q <= cnt_bin_q + 32'd1;       // 0xFFFFFFFF + 1 回绕为 0（G: 0x80000000 -> 0）
        default: ;                                         // 只读、未定义索引：写入不起作用
      endcase
    end
  end

  // ---- 读出多路器（读当前状态：同沿读写时返回写之前的状态，R-4） ----
  logic [63:0] rd_mux;
  always_comb begin
    unique case (reg_addr)
      A_ID:        rd_mux = ID_VALUE;
      A_B2G_IN:    rd_mux = b2g_in_q;
      A_B2G_OUT:   rd_mux = gray64(b2g_in_q);
      A_G2B_IN:    rd_mux = g2b_in_q;
      A_G2B_OUT:   rd_mux = bin64(g2b_in_q);
      A_CNT_VALUE: rd_mux = {32'h0, gray32(cnt_bin_q)};
      default:     rd_mux = '0;  // CNT_CLEAR/SET/STEP 与未定义索引读出 0
    endcase
  end

  // ---- 读应答（R-2：沿 t 的读在下一拍应答；R-6：rvalid=0 时 rdata=0） ----
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rvalid_q <= 1'b0;
      rdata_q  <= '0;
    end else begin
      rvalid_q <= reg_read;
      rdata_q  <= reg_read ? rd_mux : 64'h0;
    end
  end

  // R-7：rst_n 为低的拍里 reg_rvalid、reg_rdata 都为 0
  assign reg_rvalid = rvalid_q & rst_n;
  assign reg_rdata  = rdata_q & {64{rst_n}};

endmodule
