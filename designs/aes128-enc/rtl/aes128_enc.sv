// aes128_enc: AES-128 ECB encryption unit on the softreg shell (spec/architecture.md, R-0 .. R-8).
//
// Register map (reg_addr is the register index, fully decoded over 18 bits; 64-bit registers):
//   0 ID      R   0x4145_5331_3238_0001; writes ignored
//   1 STATUS  R   bit0 DONE, bit1 BUSY, other bits 0; writes ignored
//   2 KEY0    W   key bytes 0..7 (byte 0 at [63:56]); reads 0
//   3 KEY1    W   key bytes 8..15; reads 0
//   4 PT0     R/W plaintext bytes 0..7; reads the last value written
//   5 PT1     R/W plaintext bytes 8..15; reads the last value written; a write while BUSY = 0 starts a block,
//                 a write while BUSY = 1 only updates PT1 and counts in DROPPED
//   6 CT0     R   ciphertext bytes 0..7 of the last block completed; writes ignored
//   7 CT1     R   ciphertext bytes 8..15; writes ignored
//   8 BLOCKS  R   blocks completed since reset (mod 2^64); writes ignored
//   9 DROPPED R   PT1 writes refused while BUSY since reset (mod 2^64); writes ignored
//   other     R   0; writes ignored
// Every register resets to 0 (ID is a constant). Reads answer one cycle later: a read sampled at edge t is registered
// at edge t (values before that edge's updates) and reg_rvalid is high in (t, t+1); reg_rvalid = rvalid_q & rst_n.
// A block started by the PT1 write at edge t completes at edge t+10 (CT, DONE, BUSY, BLOCKS updated there), so a
// STATUS read sampled at edge t+11 is the first to read DONE = 1: L = 11 (R-1).
module aes128_enc (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h4145_5331_3238_0001;

    localparam logic [17:0] A_ID      = 18'd0;
    localparam logic [17:0] A_STATUS  = 18'd1;
    localparam logic [17:0] A_KEY0    = 18'd2;
    localparam logic [17:0] A_KEY1    = 18'd3;
    localparam logic [17:0] A_PT0     = 18'd4;
    localparam logic [17:0] A_PT1     = 18'd5;
    localparam logic [17:0] A_CT0     = 18'd6;
    localparam logic [17:0] A_CT1     = 18'd7;
    localparam logic [17:0] A_BLOCKS  = 18'd8;
    localparam logic [17:0] A_DROPPED = 18'd9;

    logic [63:0]  key0_q, key1_q, pt0_q, pt1_q;
    logic [127:0] ct_q;
    logic         done_q;
    logic [63:0]  blocks_q, dropped_q;
    logic [63:0]  rdata_q;
    logic         rvalid_q;

    logic         busy, fin;
    logic [127:0] core_y;

    wire wr_key0 = reg_write && (reg_addr == A_KEY0);
    wire wr_key1 = reg_write && (reg_addr == A_KEY1);
    wire wr_pt0  = reg_write && (reg_addr == A_PT0);
    wire wr_pt1  = reg_write && (reg_addr == A_PT1);
    wire start   = wr_pt1 && !busy;
    wire drop    = wr_pt1 && busy;

    aes128_core u_core (
        .clk   (clk),
        .rst_n (rst_n),
        .start (start),
        .key   ({key0_q, key1_q}),
        .pt    ({pt0_q, reg_wdata}),
        .busy  (busy),
        .fin   (fin),
        .y     (core_y)
    );

    // ------------------------------------------------------------------ registers written by the host, status
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            key0_q    <= '0;
            key1_q    <= '0;
            pt0_q     <= '0;
            pt1_q     <= '0;
            ct_q      <= '0;
            done_q    <= 1'b0;
            blocks_q  <= '0;
            dropped_q <= '0;
        end else begin
            if (wr_key0) key0_q <= reg_wdata;
            if (wr_key1) key1_q <= reg_wdata;
            if (wr_pt0)  pt0_q  <= reg_wdata;
            if (wr_pt1)  pt1_q  <= reg_wdata;
            if (start) begin
                done_q <= 1'b0;
            end else if (fin) begin
                done_q   <= 1'b1;
                ct_q     <= core_y;
                blocks_q <= blocks_q + 64'd1;
            end
            if (drop) dropped_q <= dropped_q + 64'd1;
        end
    end

    // ------------------------------------------------------------------ read port: one cycle, snapshot before the edge
    logic [63:0] rmux;
    always_comb begin
        case (reg_addr)
            A_ID:      rmux = ID_VALUE;
            A_STATUS:  rmux = {62'd0, busy, done_q};
            A_PT0:     rmux = pt0_q;
            A_PT1:     rmux = pt1_q;
            A_CT0:     rmux = ct_q[127:64];
            A_CT1:     rmux = ct_q[63:0];
            A_BLOCKS:  rmux = blocks_q;
            A_DROPPED: rmux = dropped_q;
            default:   rmux = 64'd0;          // KEY0, KEY1 (write-only) and undefined indexes
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rvalid_q <= 1'b0;
            rdata_q  <= '0;
        end else begin
            rvalid_q <= reg_read;
            if (reg_read) rdata_q <= rmux;
        end
    end

    assign reg_rdata  = rdata_q;
    assign reg_rvalid = rvalid_q & rst_n;
endmodule
