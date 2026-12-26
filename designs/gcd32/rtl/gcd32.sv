// gcd32: 32-bit unsigned greatest common divisor unit behind the softreg
// register bus (LongsPeak softreg shell) and, unchanged, an ASIC block on
// sky130_fd_sc_hd.
//
// Algorithm: spec/architecture.md 4.2 (bit-serial Stein binary GCD), one
// step per clock, written exactly as the spec's per-edge rules.
// Datapath (area first, one subtraction a cycle): with p = a[31:1] and
// q = b[31:1] (a, b odd: (a - b) >> 1 = p - q), one 31-bit comparator
// gt = (p > q), i.e. (a > b), and one 31-bit adder t = p + ~q + gt:
//   gt = 1: t  = p - q        = (a - b) >> 1   -> a
//   gt = 0: t  = p - q - 1, so ~t = q - p = (b - a) >> 1   -> b
// so one adder replaces the two subtractors a - b and b - a
// (notes/design.md: the variants measured and why this one).
// No timescale (spec 6), no initial, single clock, synchronous rst_n.

module gcd32 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

  // Register indices (spec 3)
  localparam logic [17:0] IDX_ID     = 18'd0;
  localparam logic [17:0] IDX_A      = 18'd1;
  localparam logic [17:0] IDX_B      = 18'd2;
  localparam logic [17:0] IDX_CTRL   = 18'd3;
  localparam logic [17:0] IDX_STATUS = 18'd4;
  localparam logic [17:0] IDX_RESULT = 18'd5;
  localparam logic [17:0] IDX_CYCLES = 18'd6;

  localparam logic [63:0] ID_VALUE = 64'h0000_0047_4344_3332;  // "GCD32"

  // phase encoding: busy = (phase != PH_IDLE)
  localparam logic [1:0] PH_IDLE  = 2'd0;
  localparam logic [1:0] PH_RUN   = 2'd1;
  localparam logic [1:0] PH_SHIFT = 2'd2;

  // Host-side operand registers
  logic [31:0] op_a, op_b;
  // Working registers
  logic [31:0] a, b;
  logic [4:0]  k;
  logic [1:0]  phase;
  logic        done;
  logic [6:0]  cycles;

  logic busy;
  assign busy = (phase != PH_IDLE);

  // Start request seen at this edge (accepted only when idle)
  logic start_req;
  assign start_req = reg_write && (reg_addr == IDX_CTRL) && reg_wdata[0];

  // ---------------------------------------------------------------- datapath
  logic        a_zero, b_zero, a_even, b_even;
  logic [30:0] p, q;
  logic        a_gt_b;
  logic [30:0] t;
  logic [30:0] a_sub;   // (a - b) >> 1 when a > b (both odd)
  logic [30:0] b_sub;   // (b - a) >> 1 when a <= b (both odd)

  assign a_zero = (a == 32'd0);
  assign b_zero = (b == 32'd0);
  assign a_even = ~a[0];
  assign b_even = ~b[0];
  assign p      = a[31:1];
  assign q      = b[31:1];
  assign a_gt_b = (p > q);
  assign t      = p + ~q + {30'd0, a_gt_b};
  assign a_sub  = t;
  assign b_sub  = ~t;

  logic [31:0] a_n, b_n;
  logic [4:0]  k_n;
  logic [1:0]  phase_n;
  logic        done_n;
  logic [6:0]  cycles_n;

  always_comb begin
    a_n      = a;
    b_n      = b;
    k_n      = k;
    phase_n  = phase;
    done_n   = done;
    cycles_n = cycles;
    case (phase)
      PH_IDLE: begin
        if (start_req) begin
          a_n      = op_a;
          b_n      = op_b;
          k_n      = 5'd0;
          phase_n  = PH_RUN;
          done_n   = 1'b0;
          cycles_n = 7'd0;
        end
      end
      PH_RUN: begin
        cycles_n = cycles + 7'd1;
        if (a_zero || b_zero) begin
          // g = (a == 0) ? b : a; one of them is 0, so g = a | b
          a_n = a | b;
          if (k == 5'd0) begin
            phase_n = PH_IDLE;
            done_n  = 1'b1;
          end else begin
            phase_n = PH_SHIFT;
          end
        end else if (a_even && b_even) begin
          a_n = {1'b0, p};
          b_n = {1'b0, q};
          k_n = k + 5'd1;
        end else if (a_even) begin
          a_n = {1'b0, p};
        end else if (b_even) begin
          b_n = {1'b0, q};
        end else if (a_gt_b) begin
          a_n = {1'b0, a_sub};
        end else begin
          b_n = {1'b0, b_sub};
        end
      end
      PH_SHIFT: begin
        cycles_n = cycles + 7'd1;
        a_n      = {a[30:0], 1'b0};
        k_n      = k - 5'd1;
        if (k == 5'd1) begin
          phase_n = PH_IDLE;
          done_n  = 1'b1;
        end
      end
      default: begin
        phase_n = PH_IDLE;
      end
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      a      <= 32'd0;
      b      <= 32'd0;
      k      <= 5'd0;
      phase  <= PH_IDLE;
      done   <= 1'b0;
      cycles <= 7'd0;
    end else begin
      a      <= a_n;
      b      <= b_n;
      k      <= k_n;
      phase  <= phase_n;
      done   <= done_n;
      cycles <= cycles_n;
    end
  end

  // ------------------------------------------------------- operand registers
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      op_a <= 32'd0;
      op_b <= 32'd0;
    end else if (reg_write) begin
      if (reg_addr == IDX_A) op_a <= reg_wdata[31:0];
      if (reg_addr == IDX_B) op_b <= reg_wdata[31:0];
    end
  end

  // --------------------------------------------------------------- read path
  // The edge that samples reg_read captures the value before that edge;
  // reg_rvalid is high for exactly the next cycle (latency 1, spec 5.2).
  logic [63:0] rd_mux;
  always_comb begin
    case (reg_addr)
      IDX_ID:     rd_mux = ID_VALUE;
      IDX_A:      rd_mux = {32'd0, op_a};
      IDX_B:      rd_mux = {32'd0, op_b};
      IDX_STATUS: rd_mux = {62'd0, done, busy};
      IDX_RESULT: rd_mux = {32'd0, a};
      IDX_CYCLES: rd_mux = {57'd0, cycles};
      default:    rd_mux = 64'd0;   // CTRL (write only) and every other index
    endcase
  end

  logic [63:0] rdata_q;
  logic        rvalid_q;
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rdata_q  <= 64'd0;
      rvalid_q <= 1'b0;
    end else begin
      rdata_q  <= rd_mux;
      rvalid_q <= reg_read;
    end
  end

  assign reg_rdata  = rdata_q;
  assign reg_rvalid = rvalid_q;

  // Bits of the write data no register holds
  logic unused_wdata;
  assign unused_wdata = ^reg_wdata[63:32] ^ (^reg_wdata[31:1]);

endmodule
