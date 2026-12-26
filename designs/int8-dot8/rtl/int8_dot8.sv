// int8_dot8 -- 8-lane signed INT8 dot-product unit on the softreg shell.
//
// Register map (64-bit words, softreg index = reg_addr, full 18-bit decode):
//   0 A      R/W  8 signed int8 lanes (lane i = bits 8i+7..8i)
//   1 B      R/W  a write stores the lanes and launches sum A[i]*B[i]
//   2 DOT    R    result of the most recent completed launch, sign-extended
//   3 ACC    R    sum of completed launches' DOTs since the last CLEAR, mod 2^64
//   4 COUNT  R    [31:0] completed launches since the last CLEAR, mod 2^32
//   5 CLEAR  W    any write zeroes ACC and COUNT (cancels launches in flight); reads 0
//   6 STATUS R    bit 0 BUSY: a launch is in the pipeline
//   others        read 0, writes ignored
//
// Pipeline (launch accepted at edge t0, spec/architecture.md R-5, L = 6):
//   edge t0   : s0 operands (A as written before t0, B = reg_wdata), valid, acc flag
//   edge t0+1 : s1 eight 16-bit signed products
//   edge t0+2 : s2 four 17-bit pair sums
//   edge t0+3 : s3 two 18-bit sums
//   edge t0+4 : s4 one 19-bit sum
//   edge t0+5 : DOT, ACC, COUNT registers updated
//   edge t0+6 : a read sampled here returns them (registered read mux, R-1)
// A CLEAR accepted at edge tc zeroes ACC/COUNT at tc and clears the acc flag of
// every entry in flight (R-9); it wins over the entry landing at tc.
module int8_dot8 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    localparam logic [17:0] IDX_A      = 18'd0;
    localparam logic [17:0] IDX_B      = 18'd1;
    localparam logic [17:0] IDX_DOT    = 18'd2;
    localparam logic [17:0] IDX_ACC    = 18'd3;
    localparam logic [17:0] IDX_COUNT  = 18'd4;
    localparam logic [17:0] IDX_CLEAR  = 18'd5;
    localparam logic [17:0] IDX_STATUS = 18'd6;

    // ------------------------------------------------------------------
    // Write decode
    // ------------------------------------------------------------------
    logic wr_a, wr_b, wr_clear;
    assign wr_a     = reg_write && (reg_addr == IDX_A);
    assign wr_b     = reg_write && (reg_addr == IDX_B);
    assign wr_clear = reg_write && (reg_addr == IDX_CLEAR);

    // ------------------------------------------------------------------
    // Architectural registers
    // ------------------------------------------------------------------
    logic [63:0] a_reg, b_reg;
    logic [63:0] dot_reg, acc_reg;
    logic [31:0] count_reg;

    // ------------------------------------------------------------------
    // Pipeline registers
    // ------------------------------------------------------------------
    // valid: the entry is in flight (BUSY, lands in DOT)
    // accf : the entry still adds to ACC/COUNT (cleared by a CLEAR in flight)
    logic [4:0]          vld;
    logic [4:0]          accf;
    logic [63:0]         s0_a, s0_b;
    logic signed [15:0]  s1_p [0:7];
    logic signed [16:0]  s2_s [0:3];
    logic signed [17:0]  s3_s [0:1];
    logic signed [18:0]  s4_s;

    logic [63:0] s4_ext;
    assign s4_ext = {{45{s4_s[18]}}, s4_s};

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            a_reg     <= '0;
            b_reg     <= '0;
            dot_reg   <= '0;
            acc_reg   <= '0;
            count_reg <= '0;
            vld       <= '0;
            accf      <= '0;
            s0_a      <= '0;
            s0_b      <= '0;
            for (int i = 0; i < 8; i++) s1_p[i] <= '0;
            for (int j = 0; j < 4; j++) s2_s[j] <= '0;
            for (int k = 0; k < 2; k++) s3_s[k] <= '0;
            s4_s      <= '0;
        end else begin
            // operand registers
            if (wr_a) a_reg <= reg_wdata;
            if (wr_b) b_reg <= reg_wdata;

            // stage 0: capture operands at the launch edge
            vld[0]  <= wr_b;
            accf[0] <= wr_b;               // a CLEAR cannot share this edge (one write)
            if (wr_b) begin
                s0_a <= a_reg;             // A made by writes at edges < t0 (R-4)
                s0_b <= reg_wdata;
            end

            // valid shifts; a CLEAR kills the accumulate flag of every entry in flight
            vld[4:1]  <= vld[3:0];
            accf[4:1] <= accf[3:0] & {4{~wr_clear}};

            // stage 1: products
            for (int i = 0; i < 8; i++)
                s1_p[i] <= $signed(s0_a[8*i +: 8]) * $signed(s0_b[8*i +: 8]);
            // stage 2: pair sums
            for (int j = 0; j < 4; j++)
                s2_s[j] <= s1_p[2*j] + s1_p[2*j+1];  // signed, 17-bit context
            // stage 3
            for (int k = 0; k < 2; k++)
                s3_s[k] <= s2_s[2*k] + s2_s[2*k+1];
            // stage 4
            s4_s <= s3_s[0] + s3_s[1];

            // stage 5: land
            if (vld[4]) dot_reg <= s4_ext;
            if (wr_clear) begin
                acc_reg   <= '0;           // CLEAR wins over a landing entry
                count_reg <= '0;
            end else if (vld[4] && accf[4]) begin
                acc_reg   <= acc_reg + s4_ext;
                count_reg <= count_reg + 32'd1;
            end
        end
    end

    // ------------------------------------------------------------------
    // Registered read mux (R-1: answered the cycle after the sampling edge)
    // ------------------------------------------------------------------
    logic [63:0] rd_mux;
    always_comb begin
        case (reg_addr)
            IDX_A:      rd_mux = a_reg;
            IDX_B:      rd_mux = b_reg;
            IDX_DOT:    rd_mux = dot_reg;
            IDX_ACC:    rd_mux = acc_reg;
            IDX_COUNT:  rd_mux = {32'd0, count_reg};
            IDX_STATUS: rd_mux = {63'd0, |vld};
            default:    rd_mux = '0;   // CLEAR and every unmapped index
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
