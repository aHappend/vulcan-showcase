// bcd_conv: 32-bit binary <-> 10-digit BCD converter, a role of the softreg shell.
// Register map, timing and function: spec/architecture.md sections 2 to 5; notes/design.md.
//
// Timing (spec section 4): a write to BIN_IN (1) or BCD_IN (2) sampled at edge t starts a
// conversion; at edge t BUSY<=1, DONE/ERR/RESULT<=0; at edge t+40 DONE<=1, BUSY<=0 and RESULT/ERR
// load the result. L = 40 is set by the cycle counter `cnt` alone, independent of the data and
// of the direction. A start during a conversion reloads the engine and restarts the count.
module bcd_conv (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [63:0] reg_wdata,  // [63:40] ignored by every register (spec section 3)
    /* verilator lint_on UNUSEDSIGNAL */
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

  localparam logic [63:0] ID_VALUE = 64'h4243_445F_434F_4E56;  // "BCD_CONV"
  localparam int unsigned L = 40;  // cycles from the start edge t to the done edge t+L

  localparam logic [17:0] A_ID          = 18'd0;
  localparam logic [17:0] A_BIN_IN      = 18'd1;
  localparam logic [17:0] A_BCD_IN      = 18'd2;
  localparam logic [17:0] A_STATUS      = 18'd3;
  localparam logic [17:0] A_RESULT      = 18'd4;
  localparam logic [17:0] A_START_COUNT = 18'd5;
  localparam logic [17:0] A_DONE_COUNT  = 18'd6;
  localparam logic [17:0] A_ERR_COUNT   = 18'd7;
  localparam logic [17:0] A_LAST_IN     = 18'd8;

  // ------------------------------------------------------------------ host-visible state
  logic [31:0] bin_in_q;
  logic [39:0] bcd_in_q;
  logic        done_q, busy_q, err_q, dir_q;
  logic [63:0] result_q;
  logic [63:0] start_count_q, done_count_q, err_count_q;
  logic [39:0] last_in_q;

  // ------------------------------------------------------------------ engine state
  logic [5:0]  cnt_q;      // before edge t+k it holds k (1..40) while busy
  logic [31:0] dd_bin_q;   // double dabble: binary bits still to shift in (MSB first)
  logic [39:0] dd_bcd_q;   // double dabble: BCD accumulator
  logic [39:0] bb_dig_q;   // BCD -> binary: digits still to fold in (most significant in [39:36])
  logic [33:0] bb_acc_q;   // BCD -> binary: sum so far (max 15 * 1111111111 < 2^34)
  logic        bb_inv_q;   // BCD -> binary: a digit > 9 was seen

  wire start_bin = reg_write && (reg_addr == A_BIN_IN);
  wire start_bcd = reg_write && (reg_addr == A_BCD_IN);
  wire start     = start_bin || start_bcd;
  wire finish    = busy_q && (cnt_q == 6'(L));

  // One double-dabble step: add 3 to every digit >= 5, then shift left bringing in the next bit.
  // dd_adj[39] is shifted out: a 32-bit value never needs an 11th digit.
  /* verilator lint_off UNUSEDSIGNAL */
  logic [39:0] dd_adj;
  /* verilator lint_on UNUSEDSIGNAL */
  always_comb begin
    for (int i = 0; i < 10; i++) begin
      dd_adj[4*i +: 4] = (dd_bcd_q[4*i +: 4] >= 4'd5) ? (dd_bcd_q[4*i +: 4] + 4'd3)
                                                       : dd_bcd_q[4*i +: 4];
    end
  end

  // One BCD -> binary step: acc * 10 + next digit.
  wire [3:0]  bb_next   = bb_dig_q[39:36];
  wire [33:0] bb_acc_nx = (bb_acc_q << 3) + (bb_acc_q << 1) + {30'd0, bb_next};

  // Final values at edge t+40 (the engines finished at t+32 and t+10 and hold since).
  wire        bb_err     = bb_inv_q || (bb_acc_q[33:32] != 2'b00);
  wire        fin_err    = dir_q && bb_err;
  wire [63:0] fin_result = !dir_q ? {24'd0, dd_bcd_q}
                         : (bb_err ? 64'd0 : {32'd0, bb_acc_q[31:0]});

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      bin_in_q      <= '0;
      bcd_in_q      <= '0;
      done_q        <= 1'b0;
      busy_q        <= 1'b0;
      err_q         <= 1'b0;
      dir_q         <= 1'b0;
      result_q      <= '0;
      start_count_q <= '0;
      done_count_q  <= '0;
      err_count_q   <= '0;
      last_in_q     <= '0;
      cnt_q         <= '0;
      dd_bin_q      <= '0;
      dd_bcd_q      <= '0;
      bb_dig_q      <= '0;
      bb_acc_q      <= '0;
      bb_inv_q      <= 1'b0;
    end else begin
      // ---- engines step while busy (a start below overrides them)
      if (busy_q && cnt_q >= 6'd1 && cnt_q <= 6'd32) begin
        dd_bcd_q <= {dd_adj[38:0], dd_bin_q[31]};
        dd_bin_q <= {dd_bin_q[30:0], 1'b0};
      end
      if (busy_q && cnt_q >= 6'd1 && cnt_q <= 6'd10) begin
        bb_acc_q <= bb_acc_nx;
        bb_inv_q <= bb_inv_q || (bb_next > 4'd9);
        bb_dig_q <= {bb_dig_q[35:0], 4'd0};
      end
      if (busy_q) cnt_q <= cnt_q + 6'd1;

      // ---- completion at edge t+40
      if (finish) begin
        busy_q       <= 1'b0;
        done_q       <= 1'b1;
        err_q        <= fin_err;
        result_q     <= fin_result;
        done_count_q <= done_count_q + 64'd1;
        err_count_q  <= err_count_q + {63'd0, fin_err};
      end

      // ---- start at edge t (wins over a completion at the same edge for STATUS/RESULT)
      if (start) begin
        busy_q        <= 1'b1;
        done_q        <= 1'b0;
        err_q         <= 1'b0;
        result_q      <= '0;
        dir_q         <= start_bcd;
        cnt_q         <= 6'd1;
        start_count_q <= start_count_q + 64'd1;
        dd_bcd_q      <= '0;
        bb_acc_q      <= '0;
        bb_inv_q      <= 1'b0;
        if (start_bin) begin
          bin_in_q  <= reg_wdata[31:0];
          last_in_q <= {8'd0, reg_wdata[31:0]};
          dd_bin_q  <= reg_wdata[31:0];
          bb_dig_q  <= '0;
        end else begin
          bcd_in_q  <= reg_wdata[39:0];
          last_in_q <= reg_wdata[39:0];
          bb_dig_q  <= reg_wdata[39:0];
          dd_bin_q  <= '0;
        end
      end
    end
  end

  // ------------------------------------------------------------------ register read, 1 cycle
  logic [63:0] rd_mux;
  always_comb begin
    unique case (reg_addr)
      A_ID:          rd_mux = ID_VALUE;
      A_BIN_IN:      rd_mux = {32'd0, bin_in_q};
      A_BCD_IN:      rd_mux = {24'd0, bcd_in_q};
      A_STATUS:      rd_mux = {60'd0, dir_q, err_q, busy_q, done_q};
      A_RESULT:      rd_mux = result_q;
      A_START_COUNT: rd_mux = start_count_q;
      A_DONE_COUNT:  rd_mux = done_count_q;
      A_ERR_COUNT:   rd_mux = err_count_q;
      A_LAST_IN:     rd_mux = {24'd0, last_in_q};
      default:       rd_mux = 64'd0;
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      reg_rvalid <= 1'b0;
      reg_rdata  <= '0;
    end else begin
      reg_rvalid <= reg_read;
      if (reg_read) reg_rdata <= rd_mux;
    end
  end

endmodule
