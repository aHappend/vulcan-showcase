`timescale 1ns/1ps
// dot_realign: one vector's beats, in vector order across the two DIMMs' FIFOs, into groups of 64 elements (spec §7).
//   Beat j of the vector (from b_first) is on DIMM vd, which starts at b_first's page parity and changes after each
//   page's last beat (pip, the beat within the page, wraps 31 -> 0).
//   h = 0 (vector starts at a beat): group g = beat g.
//   h = 1 (vector starts at byte 64 of a beat): the first beat only primes hi_q (its upper half); then group g =
//   {lower half of beat g+1, hi_q} and hi_q takes the upper half of beat g+1. The last group takes no beat when the
//   vector has no beat left (its elements are all in hi_q: N - 64(G-1) <= 32).
//   Each group goes out with its count of valid lanes (64, or N - 64(G-1) for the last group); a group is written into
//   the pair FIFO only while it has room.
module dot_realign (
    input  wire           clk,
    input  wire           rst,
    input  wire           load,
    input  wire           h0,
    input  wire  [17:0]   nb0,        // beats of the vector
    input  wire  [17:0]   g0,         // groups, ceil(N / 64)
    input  wire  [6:0]    clast0,     // valid lanes of the last group, 1..64
    input  wire           vd0,        // DIMM of the first beat
    input  wire  [4:0]    pip0,       // the first beat's place in its page
    input  wire           f0_valid,
    input  wire  [1023:0] f0_data,
    output wire           f0_ack,
    input  wire           f1_valid,
    input  wire  [1023:0] f1_data,
    output wire           f1_ack,
    input  wire           room,
    output wire           produce,
    output wire  [1023:0] o_data,
    output wire  [6:0]    o_cnt
);
    logic          h, have_hi, vd, b_zero, g_last, g_zero;
    logic [4:0]    pip;
    logic [17:0]   bl, gl;
    logic [6:0]    clast;
    logic [511:0]  hi_q;

    wire          bv = vd ? f1_valid : f0_valid;
    wire [1023:0] bd = vd ? f1_data  : f0_data;

    wire prime     = h && !have_hi && !b_zero && bv;
    wire ready_out = (!h || have_hi) && !g_zero && room;
    assign produce = ready_out && (b_zero || bv);
    wire consume   = prime || (produce && !b_zero);

    assign f0_ack = consume && !vd;
    assign f1_ack = consume && vd;
    assign o_data = h ? {bd[511:0], hi_q} : bd;
    assign o_cnt  = g_last ? clast : 7'd64;

    always_ff @(posedge clk) begin
        if (rst) begin
            h <= 1'b0; have_hi <= 1'b0; vd <= 1'b0; pip <= '0; bl <= '0; b_zero <= 1'b1;
            gl <= '0; g_last <= 1'b0; g_zero <= 1'b1; clast <= 7'd64;
        end else if (load) begin
            h <= h0; have_hi <= 1'b0; vd <= vd0; pip <= pip0;
            bl <= nb0; b_zero <= (nb0 == 18'd0);
            gl <= g0;  g_last <= (g0 == 18'd1); g_zero <= (g0 == 18'd0);
            clast <= clast0;
        end else begin
            if (consume) begin
                bl     <= bl - 18'd1;
                b_zero <= (bl == 18'd1);
                pip    <= pip + 5'd1;
                if (pip == 5'd31) vd <= ~vd;
            end
            if (prime) have_hi <= 1'b1;
            if (produce) begin
                gl     <= gl - 18'd1;
                g_last <= (gl == 18'd2);
                g_zero <= g_last;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (consume) hi_q <= bd[1023:512];
    end
endmodule
