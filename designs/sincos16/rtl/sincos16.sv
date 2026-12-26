// sincos16: the softreg role. The host writes a phase (PHASE, or PHASE_REF with its reference sin / cos), reads the
// result (RESULT, answer delayed until every write in flight has come out of the core and into the statistics) and
// reads the error statistics (per sin / cos: max |error| and the counts of error 0 / 1 / 2 / > 2, and the total).
// Register map, timing and statistics: spec/architecture.md section 4; notes/design.md.
//
// Timing (clk edges; a write sampled at Ew):
//   Ew     : wr_*_q   <= the write (phase, reference, counted flag)
//   Ew+1   : u_core samples it (E0); dl_q[0] <= the same fields
//   Ew+33  : u_core's result seen (E0 + L, L = 32); dl_q[32] holds the fields aligned with it
//   Ew+34  : res_q <= {HAVE, phase, cos, sin}; stage A: |errors| and their bins
//   Ew+35  : stage B: the statistics registers updated
//   wcnt_q = 34 after a phase write, counting down: a RESULT read is answered at the first edge X with wcnt_q == 0
//   before it (X >= Ew+35), so the answer is the latest write's and every later read sees it counted.
`timescale 1ns/1ps
module sincos16 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    // ------------------------------------------------------------------------------------------------ register map
    localparam logic [17:0] A_ID         = 18'd0;
    localparam logic [17:0] A_INFO       = 18'd1;
    localparam logic [17:0] A_PHASE      = 18'd2;
    localparam logic [17:0] A_PHASE_REF  = 18'd3;
    localparam logic [17:0] A_RESULT     = 18'd4;
    localparam logic [17:0] A_CONTROL    = 18'd5;
    localparam logic [17:0] A_SIN_MAXERR = 18'd8;
    localparam logic [17:0] A_SIN_CNT0   = 18'd9;
    localparam logic [17:0] A_SIN_CNT1   = 18'd10;
    localparam logic [17:0] A_SIN_CNT2   = 18'd11;
    localparam logic [17:0] A_SIN_CNTGT2 = 18'd12;
    localparam logic [17:0] A_COS_MAXERR = 18'd13;
    localparam logic [17:0] A_COS_CNT0   = 18'd14;
    localparam logic [17:0] A_COS_CNT1   = 18'd15;
    localparam logic [17:0] A_COS_CNT2   = 18'd16;
    localparam logic [17:0] A_COS_CNTGT2 = 18'd17;
    localparam logic [17:0] A_TOTAL      = 18'd18;

    localparam logic [63:0] ID_VALUE   = 64'h53494E434F533136;  // "SINCOS16"
    localparam logic [63:0] INFO_VALUE = 64'h0000_0000_0000_1220; // [7:0] L = 32, [15:8] ITER = 18
    localparam int          DL         = 33;                    // alignment line: Ew+1 .. Ew+33
    localparam logic [5:0]  WAIT_INIT  = 6'd34;                 // RESULT answered at Ew+35 or later

    logic rst;
    assign rst = ~rst_n;

    // ------------------------------------------------------------------------------------------------ decode
    logic wr_phase, wr_phase_ref, wr_clear, rd_result;
    assign wr_phase     = reg_write && (reg_addr == A_PHASE);
    assign wr_phase_ref = reg_write && (reg_addr == A_PHASE_REF);
    assign wr_clear     = reg_write && (reg_addr == A_CONTROL) && reg_wdata[0];
    assign rd_result    = reg_read  && (reg_addr == A_RESULT);

    /* verilator lint_off UNUSEDSIGNAL */
    logic [15:0] unused_wdata;
    assign unused_wdata = reg_wdata[63:48];
    /* verilator lint_on UNUSEDSIGNAL */

    // ------------------------------------------------------------------------------------------------ write stage
    logic        wr_v_q;                                        // a phase to the core (reset)
    logic [48:0] wr_d_q;                                        // {counted, phase, ref cos, ref sin}

    always_ff @(posedge clk) begin
        if (rst) wr_v_q <= 1'b0;
        else     wr_v_q <= wr_phase | wr_phase_ref;
        if (wr_phase | wr_phase_ref)
            wr_d_q <= {wr_phase_ref, reg_wdata[15:0], reg_wdata[47:32], reg_wdata[31:16]};
    end

    // ------------------------------------------------------------------------------------------------ core
    logic        c_valid;
    logic [15:0] c_sin, c_cos;

    sincos16_core u_core (
        .clk      (clk),
        .rst_n    (rst_n),
        .in_valid (wr_v_q),
        .in_phase (wr_d_q[47:32]),
        .out_valid(c_valid),
        .out_sin  (c_sin),
        .out_cos  (c_cos)
    );

    // alignment line: dl_q[DL-1] is the write whose result u_core shows this clock (only meaningful with c_valid)
    logic [48:0] dl_q [DL];
    always_ff @(posedge clk) begin
        dl_q[0] <= wr_d_q;
        for (int i = 1; i < DL; i++) dl_q[i] <= dl_q[i-1];
    end

    logic        al_counted;
    logic [15:0] al_phase, al_ref_cos, al_ref_sin;
    assign {al_counted, al_phase, al_ref_cos, al_ref_sin} = dl_q[DL-1];

    // ------------------------------------------------------------------------------------------------ result
    logic [48:0] res_q;                                         // {HAVE, phase, cos, sin}
    always_ff @(posedge clk) begin
        if (rst)          res_q <= '0;
        else if (c_valid) res_q <= {1'b1, al_phase, c_cos, c_sin};
    end

    // ------------------------------------------------------------------------------------------------ stage A
    // |out - ref| as signed 17-bit integers, exact: at most 65535, so 16 bits hold it
    function automatic logic [15:0] abs_diff(input logic [15:0] a, input logic [15:0] b);
        logic signed [16:0] d;
        d = $signed({a[15], a}) - $signed({b[15], b});
        abs_diff = d[16] ? 16'(-d) : 16'(d);                    // |d| <= 65535: the low 16 bits are exact
    endfunction

    function automatic logic [3:0] bin_of(input logic [15:0] e);    // one-hot: {>2, 2, 1, 0}
        bin_of = {(e > 16'd2), (e == 16'd2), (e == 16'd1), (e == 16'd0)};
    endfunction

    logic        a_v_q;
    logic [15:0] a_es_q, a_ec_q;
    logic [3:0]  a_bs_q, a_bc_q;
    logic [15:0] es_n, ec_n;
    assign es_n = abs_diff(c_sin, al_ref_sin);
    assign ec_n = abs_diff(c_cos, al_ref_cos);

    always_ff @(posedge clk) begin
        if (rst) a_v_q <= 1'b0;
        else     a_v_q <= c_valid & al_counted;
        a_es_q <= es_n;
        a_ec_q <= ec_n;
        a_bs_q <= bin_of(es_n);
        a_bc_q <= bin_of(ec_n);
    end

    // ------------------------------------------------------------------------------------------------ stage B
    logic [15:0] sin_max_q, cos_max_q;
    logic [31:0] sin_cnt_q [4];
    logic [31:0] cos_cnt_q [4];
    logic [31:0] total_q;

    always_ff @(posedge clk) begin
        if (rst || wr_clear) begin                              // clear takes effect at the CONTROL write's edge
            sin_max_q <= '0;
            cos_max_q <= '0;
            total_q   <= '0;
            for (int i = 0; i < 4; i++) begin
                sin_cnt_q[i] <= '0;
                cos_cnt_q[i] <= '0;
            end
        end else if (a_v_q) begin
            if (a_es_q > sin_max_q) sin_max_q <= a_es_q;
            if (a_ec_q > cos_max_q) cos_max_q <= a_ec_q;
            total_q <= total_q + 32'd1;
            for (int i = 0; i < 4; i++) begin
                if (a_bs_q[i]) sin_cnt_q[i] <= sin_cnt_q[i] + 32'd1;
                if (a_bc_q[i]) cos_cnt_q[i] <= cos_cnt_q[i] + 32'd1;
            end
        end
    end

    // ------------------------------------------------------------------------------------------------ reads
    logic [5:0] wcnt_q;                                         // clocks until the last write is counted
    logic       rd_pend_q;                                      // a RESULT read waits
    logic       rd_go;
    logic [63:0] rd_mux;

    assign rd_go = (rd_result | rd_pend_q) && (wcnt_q == 6'd0);

    always_comb begin
        case (reg_addr)
            A_ID:         rd_mux = ID_VALUE;
            A_INFO:       rd_mux = INFO_VALUE;
            A_SIN_MAXERR: rd_mux = {48'd0, sin_max_q};
            A_SIN_CNT0:   rd_mux = {32'd0, sin_cnt_q[0]};
            A_SIN_CNT1:   rd_mux = {32'd0, sin_cnt_q[1]};
            A_SIN_CNT2:   rd_mux = {32'd0, sin_cnt_q[2]};
            A_SIN_CNTGT2: rd_mux = {32'd0, sin_cnt_q[3]};
            A_COS_MAXERR: rd_mux = {48'd0, cos_max_q};
            A_COS_CNT0:   rd_mux = {32'd0, cos_cnt_q[0]};
            A_COS_CNT1:   rd_mux = {32'd0, cos_cnt_q[1]};
            A_COS_CNT2:   rd_mux = {32'd0, cos_cnt_q[2]};
            A_COS_CNTGT2: rd_mux = {32'd0, cos_cnt_q[3]};
            A_TOTAL:      rd_mux = {32'd0, total_q};
            default:      rd_mux = 64'd0;                       // PHASE, PHASE_REF, CONTROL, unmapped
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            wcnt_q     <= '0;
            rd_pend_q  <= 1'b0;
            reg_rvalid <= 1'b0;
            reg_rdata  <= '0;
        end else begin
            if (wr_phase | wr_phase_ref) wcnt_q <= WAIT_INIT;
            else if (wcnt_q != 6'd0)     wcnt_q <= wcnt_q - 6'd1;
            rd_pend_q  <= (rd_result | rd_pend_q) & ~rd_go;
            reg_rvalid <= rd_go | (reg_read & ~rd_result);
            if (rd_go)                       reg_rdata <= {15'd0, res_q};
            else if (reg_read & ~rd_result)  reg_rdata <= rd_mux;
        end
    end
endmodule
