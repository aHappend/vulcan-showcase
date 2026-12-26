// isqrt32: 32 位无符号整数开平方，softreg shell 的 role。
// 规格：spec/architecture.md（寄存器表第 3 节，总线时序第 4 节，计算时序第 5 节，复位第 6 节）。
// 算法：逐位（恢复式）开平方，每拍出 1 位根，16 拍；第 17 拍发布结果，完成沿 = t0+17。
module isqrt32 (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        reg_read,
  input  logic        reg_write,
  input  logic [17:0] reg_addr,
  input  logic [63:0] reg_wdata,
  output logic [63:0] reg_rdata,
  output logic        reg_rvalid
);

  localparam logic [63:0] ID_VALUE = 64'h0069_7371_7274_3332;  // "isqrt32"

  localparam logic [17:0] A_ID     = 18'd0;
  localparam logic [17:0] A_X      = 18'd1;
  localparam logic [17:0] A_STATUS = 18'd2;
  localparam logic [17:0] A_RESULT = 18'd3;
  localparam logic [17:0] A_ACCEPT = 18'd4;
  localparam logic [17:0] A_IGNORE = 18'd5;

  // ---------------- 主机可见的状态 ----------------
  logic [31:0] x_q;          // 最近一次被接受的 x
  logic        busy_q;
  logic        done_q;
  logic [15:0] res_root_q;   // RESULT[15:0]
  logic [16:0] res_rem_q;    // RESULT[48:32]
  logic [31:0] accept_cnt_q;
  logic [31:0] ignore_cnt_q;

  // ---------------- 迭代状态 ----------------
  logic [31:0] op_q;         // 尚未处理的被开方数位（每拍左移 2 位）
  logic [16:0] rem_q;        // 部分余数（< 2*root+1 <= 2^17）
  logic [15:0] root_q;       // 部分根
  logic [4:0]  step_q;       // 已做的迭代数 0..16

  // 一步迭代（组合）
  logic [18:0] rem_trial;    // {rem, 下两位}
  logic [18:0] sub_trial;    // {root, 2'b01}
  logic        ge;
  logic [18:0] rem_diff;
  logic [16:0] rem_next;
  logic [15:0] root_next;

  always_comb begin
    rem_trial = {rem_q, op_q[31:30]};
    sub_trial = {1'b0, root_q, 2'b01};
    ge        = (rem_trial >= sub_trial);
    rem_diff  = rem_trial - sub_trial;
    // 不变式：rem_next <= 2*root_next，故 17 位够用，截掉的高位恒为 0
    rem_next  = ge ? rem_diff[16:0] : rem_trial[16:0];
    root_next = {root_q[14:0], ge};
  end

  wire write_x   = reg_write && (reg_addr == A_X);
  wire accept_x  = write_x && !busy_q;
  wire ignore_x  = write_x &&  busy_q;
  wire finishing = busy_q && (step_q == 5'd16);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      x_q          <= '0;
      busy_q       <= 1'b0;
      done_q       <= 1'b0;
      res_root_q   <= '0;
      res_rem_q    <= '0;
      accept_cnt_q <= '0;
      ignore_cnt_q <= '0;
      op_q         <= '0;
      rem_q        <= '0;
      root_q       <= '0;
      step_q       <= '0;
    end else begin
      if (accept_x) begin
        // 沿 t0：接受写
        x_q          <= reg_wdata[31:0];
        op_q         <= reg_wdata[31:0];
        rem_q        <= '0;
        root_q       <= '0;
        step_q       <= '0;
        busy_q       <= 1'b1;
        done_q       <= 1'b0;
        accept_cnt_q <= accept_cnt_q + 32'd1;
      end else if (busy_q) begin
        if (finishing) begin
          // 沿 t0+17：发布结果
          res_root_q <= root_q;
          res_rem_q  <= rem_q;
          busy_q     <= 1'b0;
          done_q     <= 1'b1;
        end else begin
          // 沿 t0+1 .. t0+16：一步迭代
          op_q   <= {op_q[29:0], 2'b00};
          rem_q  <= rem_next;
          root_q <= root_next;
          step_q <= step_q + 5'd1;
        end
      end
      if (ignore_x) begin
        ignore_cnt_q <= ignore_cnt_q + 32'd1;
      end
    end
  end

  // ---------------- 读通路：固定 1 拍，返回沿前的值 ----------------
  logic [63:0] rd_mux;
  always_comb begin
    case (reg_addr)
      A_ID:     rd_mux = ID_VALUE;
      A_X:      rd_mux = {32'd0, x_q};
      A_STATUS: rd_mux = {62'd0, done_q, busy_q};
      A_RESULT: rd_mux = {15'd0, res_rem_q, 16'd0, res_root_q};
      A_ACCEPT: rd_mux = {32'd0, accept_cnt_q};
      A_IGNORE: rd_mux = {32'd0, ignore_cnt_q};
      default:  rd_mux = 64'd0;
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      reg_rvalid <= 1'b0;
      reg_rdata  <= '0;
    end else if (reg_read) begin
      reg_rvalid <= 1'b1;
      reg_rdata  <= rd_mux;
    end else begin
      reg_rvalid <= 1'b0;
      reg_rdata  <= '0;
    end
  end

  // rem_diff 的高两位按不变式恒为 0（仅在 ge 时取用）
  logic unused_ok;
  assign unused_ok = &{1'b0, rem_diff[18:17], reg_wdata[63:32]};

endmodule
