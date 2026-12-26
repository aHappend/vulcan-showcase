// sync_fifo: a 64-bit x 512-entry synchronous FIFO, register-mapped on the softreg shell.
// spec/architecture.md R-1 .. R-10; notes/design.md gives the pipeline edge by edge.
//
// Pipeline (L = 3, R-1): a read sampled at edge t
//   edge t   : stage 1 registers the strobe, reg_addr, reg_wdata (s1_*)
//   edge t+1 : executes against the state (pointers, level, flags, AE, AF); a pop's RAM read
//              address is taken; a non-POP register's value is selected into s2_val
//   edge t+2 : reg_rdata <= RAM output (pop) / s2_val; rvalid_q <= 1
//   edge t+3 : the shell samples reg_rvalid = rvalid_q & rst_n = 1 with reg_rdata.
// A write is executed at edge t+1 too, so every access at edge < t is in the state a read at
// edge t sees (R-3), and a push executed at edge x writes the RAM at x, read by a pop at x+1.

module sync_fifo #(
    parameter int WIDTH = 64,
    parameter int DEPTH = 512
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    localparam int AW = $clog2(DEPTH);      // 9: pointer width
    localparam int LW = AW + 1;             // 10: level 0..DEPTH, and AE/AF width

    // register indexes (decoded on all 18 bits)
    localparam logic [17:0] A_PUSH   = 18'd0;
    localparam logic [17:0] A_POP    = 18'd1;
    localparam logic [17:0] A_LEVEL  = 18'd2;
    localparam logic [17:0] A_STATUS = 18'd3;
    localparam logic [17:0] A_AE     = 18'd4;
    localparam logic [17:0] A_AF     = 18'd5;
    localparam logic [17:0] A_CLEAR  = 18'd6;

    localparam logic [LW-1:0] LVL_FULL = LW'(DEPTH);

    // ---------------------------------------------------------------- stage 1 (edge t)
    logic          s1_rd, s1_wr;            // reset; strobes at reset edges are dropped
    logic [17:0]   s1_addr;
    logic [63:0]   s1_wdata;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s1_rd <= 1'b0;
            s1_wr <= 1'b0;
        end else begin
            s1_rd <= reg_read;
            s1_wr <= reg_write & ~reg_read;   // R-4: read and write at one edge = read only
        end
        s1_addr  <= reg_addr;
        s1_wdata <= reg_wdata;
    end

    // ---------------------------------------------------------------- state
    logic [AW-1:0] wr_ptr, rd_ptr;
    logic [LW-1:0] level;
    logic [LW-1:0] ae_q, af_q;
    logic          underflow_q, overflow_q;

    logic empty, full, almost_empty, almost_full;
    assign empty        = (level == '0);
    assign full         = (level == LVL_FULL);
    assign almost_empty = (level <= ae_q);
    assign almost_full  = (level >= af_q);

    // ---------------------------------------------------------------- stage 2 (edge t+1): execute
    logic do_pop, do_underflow, do_push, do_overflow, do_clear, do_ae, do_af;
    assign do_pop       = s1_rd && (s1_addr == A_POP) && !empty;
    assign do_underflow = s1_rd && (s1_addr == A_POP) &&  empty;
    assign do_push      = s1_wr && (s1_addr == A_PUSH) && !full;
    assign do_overflow  = s1_wr && (s1_addr == A_PUSH) &&  full;
    assign do_clear     = s1_wr && (s1_addr == A_CLEAR);
    assign do_ae        = s1_wr && (s1_addr == A_AE);
    assign do_af        = s1_wr && (s1_addr == A_AF);

    // value of a non-POP register read (POP's comes from the RAM, or 0 on underflow)
    logic [63:0] rd_val;
    always_comb begin
        rd_val = '0;
        case (s1_addr)
            A_LEVEL:  rd_val[LW-1:0] = level;
            A_STATUS: rd_val[5:0]    = {overflow_q, underflow_q, almost_full, almost_empty, full, empty};
            A_AE:     rd_val[LW-1:0] = ae_q;
            A_AF:     rd_val[LW-1:0] = af_q;
            default:  rd_val = '0;     // PUSH, POP (underflow), CLEAR, unmapped
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            wr_ptr      <= '0;
            rd_ptr      <= '0;
            level       <= '0;
            ae_q        <= '0;
            af_q        <= LVL_FULL;
            underflow_q <= 1'b0;
            overflow_q  <= 1'b0;
        end else begin
            if (do_clear) begin
                wr_ptr      <= '0;
                rd_ptr      <= '0;
                level       <= '0;
                underflow_q <= 1'b0;
                overflow_q  <= 1'b0;
            end
            if (do_push) begin
                wr_ptr <= wr_ptr + 1'b1;
                level  <= level + 1'b1;
            end
            if (do_pop) begin
                rd_ptr <= rd_ptr + 1'b1;
                level  <= level - 1'b1;
            end
            if (do_underflow) underflow_q <= 1'b1;
            if (do_overflow)  overflow_q  <= 1'b1;
            if (do_ae)        ae_q <= s1_wdata[LW-1:0];
            if (do_af)        af_q <= s1_wdata[LW-1:0];
        end
    end

    // ---------------------------------------------------------------- storage
    // Simple dual-port RAM, one clock: written at wr_ptr by a push executed at edge x, read at
    // rd_ptr through an unconditional registered read (address taken at edge x). A pop executed
    // at edge x+1 reads the word written at x, so no read-during-write mode is relied on: the
    // ports meet at one address at one edge only when the FIFO is empty (the read is then unused)
    // or full (no write). Hence no_rw_check (don't care).
    logic [WIDTH-1:0] ram_q;
    sync_fifo_sdp #(.WIDTH(WIDTH), .DEPTH(DEPTH)) u_ram (
        .clk   (clk),
        .we    (do_push),
        .waddr (wr_ptr),
        .wdata (s1_wdata[WIDTH-1:0]),
        .raddr (rd_ptr),
        .rdata (ram_q)
    );

    logic          s2_valid;      // a read executed at the edge before
    logic          s2_pop;        // ... that popped: its data is ram_q
    logic [63:0]   s2_val;        // ... otherwise its value

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s2_valid <= 1'b0;
            s2_pop   <= 1'b0;
        end else begin
            s2_valid <= s1_rd;
            s2_pop   <= do_pop;
        end
        s2_val <= rd_val;
    end

    // ---------------------------------------------------------------- stage 3 (edge t+2): answer
    logic        rvalid_q;
    logic [63:0] rdata_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rvalid_q <= 1'b0;
        end else begin
            rvalid_q <= s2_valid;
        end
        rdata_q <= s2_pop ? 64'(ram_q) : s2_val;
    end

    // R-6: reg_rvalid is 0 at every edge sampled with rst_n = 0, the reset edge included
    assign reg_rvalid = rvalid_q & rst_n;
    assign reg_rdata  = rdata_q;

endmodule
