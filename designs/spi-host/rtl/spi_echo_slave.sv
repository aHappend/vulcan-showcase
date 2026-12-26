// spi_echo_slave - 同步回显从机模型（订单 20261225-17c2b5，spec/architecture.md 第 4 节，S-1..S-5）
//
// 只看 u_spi 的 sck、cs_n、mosi，回 miso；读 CONFIG 的 cpha、len、lsb_first、path（cpol 不需要：
// 它只数 sck 的翻转）。与主机同在 clk 上。
//   S-1 帧期间 act = path && cs_n != 4'hF；SCK 沿 = 帧期间 sck != 上一拍的 sck（sck_q）。
//   S-2 记忆值 M 复位为 0；path 的值改变时清 0（从机自己比较 path 和上一拍的 path_q，
//       在 CONFIG 写沿之后的那个沿清；下一帧最早在写沿 +2 起始，所以帧看到的 M 与“写沿清”相同）。
//   S-3 miso 组合输出：e = 本帧此前已看到的沿数 + 当拍是否翻转；
//       CPHA=0 位序号 j = min(e/2, N-1)；CPHA=1 j = max(0, (e-1)/2)；miso = M 的第 j 位；帧外 0。
//   S-4 当拍是采样沿 A_j（翻转的是第 k 个沿，k 与 CPHA 同奇偶）时，在这一拍结束的沿 A_j+1 采 mosi。
//   S-5 cs_n 回到全高的那一拍（act=0、act_q=1）结束的沿 e_end+1：M <= 收到的 N 位字，高位补 0。
module spi_echo_slave (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        sck,
  input  logic [3:0]  cs_n,
  input  logic        mosi,
  output logic        miso,
  input  logic        cfg_cpol,
  input  logic        cfg_cpha,
  input  logic [1:0]  cfg_len,
  input  logic        cfg_lsb_first,
  input  logic        cfg_path
);
  logic        sck_q, act_q, path_q;
  logic [6:0]  ecnt;         // 本帧此前各拍看到的 SCK 沿数
  logic [31:0] m;            // 记忆值 M
  logic [31:0] rsh;          // 接收移位寄存器（总是左移，第 0 位最终在 [N-1]）

  wire        act      = cfg_path && (cs_n != 4'hF);
  wire        sedge    = act && (sck != sck_q);
  wire [6:0]  ecnt_eff = act_q ? ecnt : 7'd0;
  wire [6:0]  e        = ecnt_eff + {6'd0, sedge};
  wire [5:0]  nbits    = (cfg_len == 2'd0) ? 6'd8 : (cfg_len == 2'd1) ? 6'd16 : 6'd32;
  wire [5:0]  nm1      = nbits - 6'd1;

  // 位序号 j
  logic [6:0] j_raw;
  logic [5:0] j;
  always_comb begin
    if (!cfg_cpha)          j_raw = {1'b0, e[6:1]};
    else if (e == 7'd0)     j_raw = 7'd0;
    else                    j_raw = {1'b0, e[6:1]} - {6'd0, ~e[0]};   // (e-1)/2 取整
    j = (j_raw > {1'b0, nm1}) ? nm1 : j_raw[5:0];
  end
  wire [5:0] idx  = cfg_lsb_first ? j : (nm1 - j);
  assign miso = act && m[idx[4:0]];

  // 收到的字
  wire        do_smp = sedge && (ecnt_eff[0] == cfg_cpha);
  wire [31:0] rsh_base = act_q ? rsh : 32'd0;
  function automatic logic [31:0] rev32(input logic [31:0] x);
    for (int i = 0; i < 32; i++) rev32[i] = x[31-i];
  endfunction
  wire [31:0] rrev = rev32(rsh);
  logic [31:0] word;
  always_comb begin
    if (!cfg_lsb_first)       word = rsh;
    else if (cfg_len == 2'd0) word = {24'd0, rrev[31:24]};
    else if (cfg_len == 2'd1) word = {16'd0, rrev[31:16]};
    else                      word = rrev;
  end
  wire stop = !act && act_q;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      sck_q <= 1'b0; act_q <= 1'b0; path_q <= 1'b0;
      ecnt <= 7'd0; m <= 32'd0; rsh <= 32'd0;
    end else begin
      sck_q  <= sck;
      act_q  <= act;
      path_q <= cfg_path;
      ecnt   <= act ? e : 7'd0;
      if (do_smp)       rsh <= {rsh_base[30:0], mosi};
      else if (act)     rsh <= rsh_base;
      if (cfg_path != path_q) m <= 32'd0;            // S-2
      else if (stop)          m <= word;             // S-5
    end
  end

  /* verilator lint_off UNUSEDSIGNAL */
  wire unused_ok = &{1'b0, cfg_cpol, idx[5]};
  /* verilator lint_on UNUSEDSIGNAL */
endmodule
