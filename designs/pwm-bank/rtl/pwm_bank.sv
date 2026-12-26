// pwm_bank: 8 通道 PWM/定时器组，softreg shell 上的 role（spec/architecture.md）。
// 一个时钟 clk（100 MHz），rst_n 低有效同步复位。读延迟 L=1（R2）。
// 规则编号 R1..R8 见 spec §3，通道推进见 spec §4，寄存器表见 spec §5。
module pwm_bank (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

  localparam int NCH = 8;

  // ---------------- 全局状态 ----------------
  logic [31:0] enable_r;       // ENABLE：低 32 位全部存储，只有 [7:0] 起作用
  logic [31:0] rem;            // RUN 剩余拍数
  logic        busy;           // 恒等于 rem != 0

  // 各通道寄存器的读出（每个通道的寄存器在 g_ch 内）
  logic [31:0] period_q [NCH];
  logic [31:0] duty_q   [NCH];
  logic [31:0] count_q  [NCH];
  logic [31:0] high_q   [NCH];
  logic [31:0] wraps_q  [NCH];
  logic [NCH-1:0] pwm;         // 内部信号（spec §1）：使能 且 COUNT < DUTY

  logic [31:0] wd;
  assign wd = reg_wdata[31:0];

  // ---------------- 地址译码（18 位全译码，R7） ----------------
  // 全局：0x000..0x003，reg_addr[17:2] == 0
  // 通道：0x100..0x13F，reg_addr[17:6] == 12'h004；reg_addr[5:3] 通道号，reg_addr[2:0] 字段 0..4
  logic        is_glob, is_chan;
  logic [2:0]  a_ch, a_fld;
  assign is_glob = (reg_addr[17:2] == 16'd0);
  assign is_chan = (reg_addr[17:6] == 12'h004);
  assign a_ch    = reg_addr[5:3];
  assign a_fld   = reg_addr[2:0];

  // 写被接受：S(t-1) 中 BUSY=0（R5）；复位时整个 always_ff 走复位分支（R1）
  logic wr_ok;
  assign wr_ok = reg_write && !busy;

  logic wr_run, wr_clear, wr_enable;
  assign wr_run    = wr_ok && is_glob && (reg_addr[1:0] == 2'd0);
  assign wr_clear  = wr_ok && is_glob && (reg_addr[1:0] == 2'd2);
  assign wr_enable = wr_ok && is_glob && (reg_addr[1:0] == 2'd3);

  // ---------------- RUN / BUSY（R4） ----------------
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rem      <= 32'd0;
      busy     <= 1'b0;
      enable_r <= 32'd0;
    end else begin
      if (busy) begin
        // 运行拍：REM 减 1；REM 由 1 变 0 的沿 BUSY 同时变 0
        rem  <= rem - 32'd1;
        busy <= (rem != 32'd1);
      end else if (wr_run && (wd != 32'd0)) begin
        // 沿 W：REM=N、BUSY=1，本沿不推进
        rem  <= wd;
        busy <= 1'b1;
      end
      if (wr_enable) enable_r <= wd;
    end
  end

  // ---------------- 通道（§4 推进、R6 CLEAR、PERIOD/DUTY 写） ----------------
  genvar gi;
  generate
    for (gi = 0; gi < NCH; gi = gi + 1) begin : g_ch
      logic [31:0] period, pm1, duty, count, high, wraps;
      logic        wr_per, wr_duty, step;

      assign wr_per  = wr_ok && is_chan && (a_ch == gi) && (a_fld == 3'd0);
      assign wr_duty = wr_ok && is_chan && (a_ch == gi) && (a_fld == 3'd1);
      assign step    = busy && enable_r[gi];

      always_ff @(posedge clk) begin
        if (!rst_n) begin
          period <= 32'd0;
          pm1    <= 32'hFFFF_FFFF;   // 与 PERIOD=0 一致
          duty   <= 32'd0;
          count  <= 32'd0;
          high   <= 32'd0;
          wraps  <= 32'd0;
        end else begin
          if (wr_per) begin
            period <= wd;
            pm1    <= wd - 32'd1;
          end
          if (wr_duty) duty <= wd;
          if (wr_clear) begin
            count <= 32'd0;
            high  <= 32'd0;
            wraps <= 32'd0;
          end else if (step) begin
            if (count < duty) high <= high + 32'd1;
            if (count >= pm1) begin
              count <= 32'd0;
              wraps <= wraps + 32'd1;
            end else begin
              count <= count + 32'd1;
            end
          end
        end
      end

      assign period_q[gi] = period;
      assign duty_q[gi]   = duty;
      assign count_q[gi]  = count;
      assign high_q[gi]   = high;
      assign wraps_q[gi]  = wraps;
      assign pwm[gi]      = enable_r[gi] && (count < duty);
    end
  endgenerate

  // ---------------- 读（R2，L=1，读 S(t-1)） ----------------
  logic [31:0] rd_mux;
  always_comb begin
    rd_mux = 32'd0;
    if (is_glob) begin
      case (reg_addr[1:0])
        2'd0:    rd_mux = rem;
        2'd1:    rd_mux = {31'd0, busy};
        2'd3:    rd_mux = enable_r;
        default: rd_mux = 32'd0;
      endcase
    end else if (is_chan) begin
      case (a_fld)
        3'd0:    rd_mux = period_q[a_ch];
        3'd1:    rd_mux = duty_q[a_ch];
        3'd2:    rd_mux = count_q[a_ch];
        3'd3:    rd_mux = high_q[a_ch];
        3'd4:    rd_mux = wraps_q[a_ch];
        default: rd_mux = 32'd0;
      endcase
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      reg_rvalid <= 1'b0;
      reg_rdata  <= 64'd0;
    end else begin
      reg_rvalid <= reg_read;
      reg_rdata  <= reg_read ? {32'd0, rd_mux} : 64'd0;
    end
  end

  // 未用的输入位与只供观察的内部信号
  /* verilator lint_off UNUSEDSIGNAL */
  logic unused_sink;
  assign unused_sink = ^{reg_wdata[63:32], pwm};
  /* verilator lint_on UNUSEDSIGNAL */

endmodule
