// cam16: 16-entry ternary CAM on the LongsPeak softreg shell.
// Spec: spec/architecture.md (contract version 1).
//
// - One clock (clk, 100 MHz), synchronous active-low reset rst_n.
// - Read latency fixed at 1 cycle (READ_LAT = 1): a read sampled at edge t
//   is answered with reg_rvalid high in the cycle after edge t, its data the
//   state before edge t (before any write taking effect at edge t).
// - reg_rvalid = rvalid_q & rst_n: low in every cycle rst_n is low.
// - Table in flip-flops; a LOOKUP write computes hits, lowest index, its
//   value and the hit count in the same cycle and registers them in RESULT.
// - Full 18-bit address decode; undefined indexes read 0, writes ignored.

module cam16 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

  // ------------------------------------------------------------------
  // Register indexes
  // ------------------------------------------------------------------
  localparam logic [17:0] A_ID           = 18'd0;
  localparam logic [17:0] A_KEY_MASK     = 18'd1;
  localparam logic [17:0] A_VALUE        = 18'd2;
  localparam logic [17:0] A_CMD          = 18'd3;
  localparam logic [17:0] A_LOOKUP       = 18'd4;
  localparam logic [17:0] A_RESULT       = 18'd5;
  localparam logic [17:0] A_VALID        = 18'd6;
  localparam logic [17:0] A_SEL          = 18'd7;
  localparam logic [17:0] A_ENTRY_KM     = 18'd8;
  localparam logic [17:0] A_ENTRY_V      = 18'd9;
  localparam logic [17:0] A_WR_COUNT     = 18'd10;
  localparam logic [17:0] A_INV_COUNT    = 18'd11;
  localparam logic [17:0] A_LOOKUP_COUNT = 18'd12;

  localparam logic [63:0] ID_VALUE = 64'h0000_0043_414D_3136;  // "CAM16"

  localparam logic [1:0] OP_WRITE = 2'b01;
  localparam logic [1:0] OP_INV   = 2'b10;

  // ------------------------------------------------------------------
  // State
  // ------------------------------------------------------------------
  logic [63:0] key_mask_q;   // [31:0] key, [63:32] mask
  logic [31:0] value_q;
  logic [31:0] lookup_q;     // key of the latest lookup
  logic [31:0] res_val_q;
  logic [3:0]  res_idx_q;
  logic        res_hit_q;
  logic [4:0]  res_cnt_q;
  logic [3:0]  sel_q;
  logic [31:0] wr_cnt_q;
  logic [31:0] inv_cnt_q;
  logic [31:0] lk_cnt_q;

  logic [31:0] ent_key  [16];
  logic [31:0] ent_mask [16];
  logic [31:0] ent_val  [16];
  logic [15:0] ent_vld;

  logic [63:0] rdata_q;
  logic        rvalid_q;

  // ------------------------------------------------------------------
  // Write decode (full 18-bit address)
  // ------------------------------------------------------------------
  logic       we_km, we_val, we_cmd, we_lk, we_sel;
  logic [3:0] cmd_idx;
  logic [1:0] cmd_op;
  logic       do_write, do_inv;

  assign we_km  = reg_write && (reg_addr == A_KEY_MASK);
  assign we_val = reg_write && (reg_addr == A_VALUE);
  assign we_cmd = reg_write && (reg_addr == A_CMD);
  assign we_lk  = reg_write && (reg_addr == A_LOOKUP);
  assign we_sel = reg_write && (reg_addr == A_SEL);

  assign cmd_idx  = reg_wdata[3:0];
  assign cmd_op   = reg_wdata[9:8];
  assign do_write = we_cmd && (cmd_op == OP_WRITE);
  assign do_inv   = we_cmd && (cmd_op == OP_INV);

  // ------------------------------------------------------------------
  // Lookup (combinational, on the table before this edge)
  // ------------------------------------------------------------------
  logic [31:0] lk_key;
  logic [15:0] hit;
  logic [15:0] first_oh;     // lowest hit, one-hot
  logic [31:0] lk_val;
  logic [3:0]  lk_idx;
  logic [4:0]  lk_cnt;

  assign lk_key = reg_wdata[31:0];

  always_comb begin
    for (int i = 0; i < 16; i++) begin
      hit[i] = ent_vld[i] && (((lk_key ^ ent_key[i]) & ent_mask[i]) == 32'd0);
    end
  end

  // Lowest set bit: hit & (~hit + 1). All zero when nothing hits.
  assign first_oh = hit & (~hit + 16'd1);

  always_comb begin
    lk_val = 32'd0;
    lk_idx = 4'd0;
    lk_cnt = 5'd0;
    for (int i = 0; i < 16; i++) begin
      lk_val = lk_val | (ent_val[i] & {32{first_oh[i]}});
      lk_idx = lk_idx | (4'(i) & {4{first_oh[i]}});
      lk_cnt = lk_cnt + {4'd0, hit[i]};
    end
  end

  // ------------------------------------------------------------------
  // Table: one always_ff per entry
  // ------------------------------------------------------------------
  genvar gi;
  generate
    for (gi = 0; gi < 16; gi = gi + 1) begin : g_ent
      always_ff @(posedge clk) begin
        if (!rst_n) begin
          ent_key[gi]  <= 32'd0;
          ent_mask[gi] <= 32'd0;
          ent_val[gi]  <= 32'd0;
          ent_vld[gi]  <= 1'b0;
        end else if (cmd_idx == 4'(gi)) begin
          if (do_write) begin
            ent_key[gi]  <= key_mask_q[31:0];
            ent_mask[gi] <= key_mask_q[63:32];
            ent_val[gi]  <= value_q;
            ent_vld[gi]  <= 1'b1;
          end else if (do_inv) begin
            ent_vld[gi]  <= 1'b0;
          end
        end
      end
    end
  endgenerate

  // ------------------------------------------------------------------
  // Host registers, result and counters
  // ------------------------------------------------------------------
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      key_mask_q <= 64'd0;
      value_q    <= 32'd0;
      lookup_q   <= 32'd0;
      res_val_q  <= 32'd0;
      res_idx_q  <= 4'd0;
      res_hit_q  <= 1'b0;
      res_cnt_q  <= 5'd0;
      sel_q      <= 4'd0;
      wr_cnt_q   <= 32'd0;
      inv_cnt_q  <= 32'd0;
      lk_cnt_q   <= 32'd0;
    end else begin
      if (we_km)  key_mask_q <= reg_wdata;
      if (we_val) value_q    <= reg_wdata[31:0];
      if (we_sel) sel_q      <= reg_wdata[3:0];
      if (we_lk) begin
        lookup_q  <= lk_key;
        res_val_q <= lk_val;
        res_idx_q <= lk_idx;
        res_hit_q <= (lk_cnt != 5'd0);
        res_cnt_q <= lk_cnt;
        lk_cnt_q  <= lk_cnt_q + 32'd1;
      end
      if (do_write) wr_cnt_q  <= wr_cnt_q + 32'd1;
      if (do_inv)   inv_cnt_q <= inv_cnt_q + 32'd1;
    end
  end

  // ------------------------------------------------------------------
  // Read path: data of the state before this edge, answered next cycle
  // ------------------------------------------------------------------
  logic [63:0] rd_mux;

  always_comb begin
    case (reg_addr)
      A_ID:           rd_mux = ID_VALUE;
      A_KEY_MASK:     rd_mux = key_mask_q;
      A_VALUE:        rd_mux = {32'd0, value_q};
      A_LOOKUP:       rd_mux = {32'd0, lookup_q};
      A_RESULT:       rd_mux = {11'd0, res_cnt_q, 7'd0, res_hit_q, 4'd0, res_idx_q, res_val_q};
      A_VALID:        rd_mux = {48'd0, ent_vld};
      A_SEL:          rd_mux = {60'd0, sel_q};
      A_ENTRY_KM:     rd_mux = {ent_mask[sel_q], ent_key[sel_q]};
      A_ENTRY_V:      rd_mux = {31'd0, ent_vld[sel_q], ent_val[sel_q]};
      A_WR_COUNT:     rd_mux = {32'd0, wr_cnt_q};
      A_INV_COUNT:    rd_mux = {32'd0, inv_cnt_q};
      A_LOOKUP_COUNT: rd_mux = {32'd0, lk_cnt_q};
      default:        rd_mux = 64'd0;   // CMD (3) and 13..262143
    endcase
  end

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
  assign reg_rvalid = rvalid_q & rst_n;

endmodule
