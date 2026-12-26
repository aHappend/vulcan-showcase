`timescale 1ns/1ps
// dot_stream: the page cursor of one vector on one DIMM, and the credit of that (vector, DIMM) beat FIFO (spec §6, §7).
//   Beats are flat beat numbers (flat byte address / 128, 25 bits); a page is 32 beats; the vector's pages on this
//   DIMM are every other page. cur is the first beat of the next burst, bl the vector's last beat.
//   After each change of cur (load, pick) the stream is stale for one cycle while the burst of cur is computed and
//   registered beside the next cursor (the start of the page after next), so no adder follows the pick.
//   Burst of cur (spec §6): one command per page, from cur to the page's end or to bl, whichever comes first. It is
//   this DIMM's last burst of the vector when bl lies in cur's page or in the next one (the other DIMM's).
//   Credit: 512 at load; a pick reserves len, a beat taken from the FIFO (ret) returns 1. The check credit >= len is
//   registered (cr_ok): in the stale cycle against the new len (no pick can happen then), else against len; between a
//   check and its use the credit can only grow, except by this stream's own pick, after which it is stale again.
module dot_stream (
    input  wire         clk,
    input  wire         rst,
    input  wire         load,
    input  wire  [24:0] init_cur,
    input  wire         init_act,
    input  wire  [24:0] init_bl,
    input  wire         pick,       // the issuer takes this stream's burst (only while ok)
    input  wire         ret,        // one beat of this stream's FIFO was taken
    output wire         want,       // a burst is ready to go
    output wire         ok,         // ... and its credit is there
    output wire         active,     // bursts remain (want, or being computed)
    output logic [5:0]  len,        // burstcount, 1..32
    output logic [31:0] addr        // DIMM byte address of the burst
);
    logic [24:0] cur, bl;
    logic        act, stale, last, cr_ok;
    logic [19:0] nxt_page;
    logic [9:0]  credit;

    // the burst of cur (used in the stale cycle)
    wire        same_page = (cur[24:5] == bl[24:5]);
    wire [20:0] cur_p2    = {1'b0, cur[24:5]} + 21'd2;
    wire        is_last   = ({1'b0, bl[24:5]} < cur_p2);
    wire [5:0]  new_len   = same_page ? ({1'b0, bl[4:0]} - {1'b0, cur[4:0]} + 6'd1) : (6'd32 - {1'b0, cur[4:0]});

    always_ff @(posedge clk) begin
        if (rst) begin
            act <= 1'b0; stale <= 1'b1; credit <= 10'd512; cr_ok <= 1'b0;
            cur <= '0; bl <= '0; last <= 1'b0; nxt_page <= '0; len <= 6'd0; addr <= '0;
        end else if (load) begin
            cur <= init_cur; bl <= init_bl; act <= init_act; stale <= 1'b1; credit <= 10'd512; cr_ok <= 1'b0;
        end else begin
            credit <= credit - (pick ? {4'd0, len} : 10'd0) + {9'd0, ret};
            if (pick) begin
                if (last) act <= 1'b0;
                else      cur <= {nxt_page, 5'd0};
                stale <= 1'b1;
                cr_ok <= 1'b0;
            end else if (stale) begin
                last     <= is_last;
                len      <= new_len;
                nxt_page <= cur_p2[19:0];
                addr     <= {1'b0, cur[24:6], cur[4:0], 7'd0};
                cr_ok    <= (credit >= {4'd0, new_len});
                stale    <= 1'b0;
            end else begin
                cr_ok    <= (credit >= {4'd0, len});
            end
        end
    end

    assign want   = act && !stale;
    assign ok     = want && cr_ok;
    assign active = act;
endmodule
