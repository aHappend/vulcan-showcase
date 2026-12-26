// biquad: 直接 I 型二阶 IIR 滤波器，softreg shell 的 role（spec/architecture.md）。
// 单时钟 clk，rst_n 低有效同步复位。设计说明见 notes/design.md。

module biquad (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        reg_read,
  input  logic        reg_write,
  input  logic [17:0] reg_addr,
  input  logic [63:0] reg_wdata,
  output logic [63:0] reg_rdata,
  output logic        reg_rvalid
);
  localparam logic [63:0] ID_VALUE = 64'h4249_5155_4144_0001;   // "BIQUAD" + 版本 1
  localparam logic [10:0] FULL     = 11'd1024;

  // ------------------------------------------------------------ 地址译码（18 位全译码）
  logic a_id, a_ctrl, a_status, a_sample, a_out, a_inc, a_popc, a_dropc;
  logic a_b0, a_b1, a_b2, a_a1, a_a2;
  assign a_id     = (reg_addr == 18'd0);
  assign a_ctrl   = (reg_addr == 18'd1);
  assign a_status = (reg_addr == 18'd2);
  assign a_sample = (reg_addr == 18'd3);
  assign a_out    = (reg_addr == 18'd4);
  assign a_inc    = (reg_addr == 18'd5);
  assign a_popc   = (reg_addr == 18'd6);
  assign a_dropc  = (reg_addr == 18'd7);
  assign a_b0     = (reg_addr == 18'd8);
  assign a_b1     = (reg_addr == 18'd9);
  assign a_b2     = (reg_addr == 18'd10);
  assign a_a1     = (reg_addr == 18'd11);
  assign a_a2     = (reg_addr == 18'd12);

  // ------------------------------------------------------------ 状态寄存器
  logic [15:0] b0_q, b1_q, b2_q, a1_q, a2_q;          // 系数（Q2.14 原始字）
  logic [10:0] occ_q;                                  // OCCUPANCY 0..1024
  logic [10:0] outcnt_q;                               // OUT_COUNT 0..1024
  logic [10:0] qcnt_q;                                 // 已接受、尚未发射到运算单元的采样数
  logic [9:0]  in_wp_q, in_rp_q, out_wp_q, out_rp_q;   // 两个环形缓冲的指针
  logic        overflow_q;
  logic [63:0] in_count_q, pop_count_q, drop_count_q;

  // 本拍的访问（第 t 拍，在该拍末的上升沿生效）
  logic clear, smp_wr, accept, drop, pop;
  assign clear  = reg_write & a_ctrl & reg_wdata[0];
  assign smp_wr = reg_write & a_sample;
  assign accept = smp_wr & (occ_q != FULL);
  assign drop   = smp_wr & (occ_q == FULL);
  assign pop    = reg_read & a_out & (outcnt_q != 11'd0);

  // ------------------------------------------------------------ 输入队列：{b0,b1,b2,a1,a2,x} 96 位快照
  logic [95:0] inq_wdata, inq_rdata;
  logic        issue;
  assign inq_wdata = {b0_q, b1_q, b2_q, a1_q, a2_q, reg_wdata[15:0]};

  biquad_sdp_ram #(.DW(96), .AW(10)) u_inq (
    .clk   (clk),
    .we    (accept),
    .waddr (in_wp_q),
    .wdata (inq_wdata),
    .raddr (in_rp_q),
    .rdata (inq_rdata)
  );

  // ------------------------------------------------------------ 运算单元（每采样 4 级，II = 4）
  // 第 i 拍 issue（给队列 RAM 地址） → v0：RAM 数据有效，锁存操作数和状态
  // → v1：5 个 16x16 乘积 → v2：35 位累加 → v3：舍入饱和，写输出缓冲、更新状态。
  logic v0_q, v1_q, v2_q, v3_q;
  assign issue = (qcnt_q != 11'd0) & ~v0_q & ~v1_q & ~v2_q;

  logic signed [15:0] x1_q, x2_q, y1_q, y2_q;          // 直接 I 型状态

  logic signed [15:0] ob0, ob1, ob2, oa1, oa2, ox, ox1, ox2, oy1, oy2;
  logic signed [31:0] p0_q, p1_q, p2_q, p3_q, p4_q;
  logic signed [34:0] acc_q;
  /* verilator lint_off UNUSEDSIGNAL */
  logic signed [34:0] rnd;            // 低 14 位被右移丢掉
  /* verilator lint_on UNUSEDSIGNAL */
  logic signed [20:0] sh;
  logic signed [15:0] y_sat;

  always_ff @(posedge clk) begin
    // 操作数级（无复位，只在 v0 装载，保持到下一个采样的 v0：v3 级更新状态还要用 ox、ox1、oy1）
    if (v0_q) begin
      ob0 <= inq_rdata[95:80];
      ob1 <= inq_rdata[79:64];
      ob2 <= inq_rdata[63:48];
      oa1 <= inq_rdata[47:32];
      oa2 <= inq_rdata[31:16];
      ox  <= inq_rdata[15:0];
      ox1 <= x1_q;
      ox2 <= x2_q;
      oy1 <= y1_q;
      oy2 <= y2_q;
    end
    // 乘积级
    p0_q <= ob0 * ox;
    p1_q <= ob1 * ox1;
    p2_q <= ob2 * ox2;
    p3_q <= oa1 * oy1;
    p4_q <= oa2 * oy2;
    // 累加级：|acc| <= 5*2^30 < 2^33，35 位有符号不溢出
    acc_q <= 35'(p0_q) + 35'(p1_q) + 35'(p2_q) - 35'(p3_q) - 35'(p4_q);
  end

  // 舍入（+2^13 后算术右移 14 位：正好一半向正无穷）并饱和到 16 位
  always_comb begin
    rnd = acc_q + 35'sd8192;
    sh  = rnd[34:14];
    if (sh > 21'sd32767)       y_sat = 16'sh7FFF;
    else if (sh < -21'sd32768) y_sat = -16'sh8000;
    else                       y_sat = sh[15:0];
  end

  logic push;
  assign push = v3_q & ~clear;

  // ------------------------------------------------------------ 输出缓冲 1024 x 16
  logic [15:0] outb_rdata;
  biquad_sdp_ram #(.DW(16), .AW(10)) u_outb (
    .clk   (clk),
    .we    (push),
    .waddr (out_wp_q),
    .wdata (y_sat),
    .raddr (out_rp_q),
    .rdata (outb_rdata)
  );

  // ------------------------------------------------------------ 控制、计数与状态更新
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      b0_q <= '0; b1_q <= '0; b2_q <= '0; a1_q <= '0; a2_q <= '0;
      occ_q <= '0; outcnt_q <= '0; qcnt_q <= '0;
      in_wp_q <= '0; in_rp_q <= '0; out_wp_q <= '0; out_rp_q <= '0;
      overflow_q <= 1'b0;
      in_count_q <= '0; pop_count_q <= '0; drop_count_q <= '0;
      v0_q <= 1'b0; v1_q <= 1'b0; v2_q <= 1'b0; v3_q <= 1'b0;
      x1_q <= '0; x2_q <= '0; y1_q <= '0; y2_q <= '0;
    end else begin
      // 系数写（清除不改系数）
      if (reg_write & a_b0) b0_q <= reg_wdata[15:0];
      if (reg_write & a_b1) b1_q <= reg_wdata[15:0];
      if (reg_write & a_b2) b2_q <= reg_wdata[15:0];
      if (reg_write & a_a1) a1_q <= reg_wdata[15:0];
      if (reg_write & a_a2) a2_q <= reg_wdata[15:0];

      // 计数器：只有复位清零
      if (accept) in_count_q   <= in_count_q + 64'd1;
      if (pop)    pop_count_q  <= pop_count_q + 64'd1;
      if (drop)   drop_count_q <= drop_count_q + 64'd1;

      if (clear) begin
        // 清除：作废所有 < c 拍的采样（排队、计算中、待读），状态和溢出标志清零
        occ_q <= '0; outcnt_q <= '0; qcnt_q <= '0;
        in_wp_q <= '0; in_rp_q <= '0; out_wp_q <= '0; out_rp_q <= '0;
        overflow_q <= 1'b0;
        v0_q <= 1'b0; v1_q <= 1'b0; v2_q <= 1'b0; v3_q <= 1'b0;
        x1_q <= '0; x2_q <= '0; y1_q <= '0; y2_q <= '0;
      end else begin
        occ_q    <= occ_q + 11'(accept) - 11'(pop);
        outcnt_q <= outcnt_q + 11'(push) - 11'(pop);
        qcnt_q   <= qcnt_q + 11'(accept) - 11'(issue);
        if (accept) in_wp_q  <= in_wp_q + 10'd1;
        if (issue)  in_rp_q  <= in_rp_q + 10'd1;
        if (push)   out_wp_q <= out_wp_q + 10'd1;
        if (pop)    out_rp_q <= out_rp_q + 10'd1;
        if (drop)   overflow_q <= 1'b1;
        v0_q <= issue;
        v1_q <= v0_q;
        v2_q <= v1_q;
        v3_q <= v2_q;
        if (v3_q) begin
          x2_q <= ox1;
          x1_q <= ox;
          y2_q <= oy1;
          y1_q <= y_sat;
        end
      end
    end
  end

  // ------------------------------------------------------------ 读通路（R = 2）
  // 第 t 拍：reg_read 采样，同时锁存第 t 拍的寄存器值（rd1_*）；OUT 读的 RAM 地址为 out_rp_q。
  // 第 t+1 拍：RAM 数据有效，选出读数，锁进 rdata_q / rvalid_q。
  // 第 t+2 拍：reg_rvalid = rvalid_q & rst_n。
  logic [63:0] rd_mux;
  logic [63:0] status_word;
  assign status_word = {30'b0, (occ_q != outcnt_q), overflow_q,
                        5'b0, occ_q, 5'b0, outcnt_q};

  always_comb begin
    rd_mux = 64'd0;
    if (a_id)     rd_mux = ID_VALUE;
    if (a_status) rd_mux = status_word;
    if (a_inc)    rd_mux = in_count_q;
    if (a_popc)   rd_mux = pop_count_q;
    if (a_dropc)  rd_mux = drop_count_q;
    if (a_b0)     rd_mux = {48'b0, b0_q};
    if (a_b1)     rd_mux = {48'b0, b1_q};
    if (a_b2)     rd_mux = {48'b0, b2_q};
    if (a_a1)     rd_mux = {48'b0, a1_q};
    if (a_a2)     rd_mux = {48'b0, a2_q};
  end

  logic        rd1_v, rd1_out, rd1_ok, rvalid_q;
  logic [63:0] rd1_data, rdata_q;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rd1_v    <= 1'b0;
      rd1_out  <= 1'b0;
      rd1_ok   <= 1'b0;
      rd1_data <= '0;
      rvalid_q <= 1'b0;
      rdata_q  <= '0;
    end else begin
      rd1_v    <= reg_read;
      rd1_out  <= reg_read & a_out;
      rd1_ok   <= (outcnt_q != 11'd0);
      rd1_data <= rd_mux;
      rvalid_q <= rd1_v;
      if (rd1_out) rdata_q <= rd1_ok ? {47'b0, 1'b1, outb_rdata} : 64'd0;
      else         rdata_q <= rd1_data;
    end
  end

  assign reg_rdata  = rdata_q;
  assign reg_rvalid = rvalid_q & rst_n;   // rst_n 为低的拍 rvalid 一定为 0

  logic unused_wdata;
  assign unused_wdata = &{1'b0, reg_wdata[63:16]};
endmodule
