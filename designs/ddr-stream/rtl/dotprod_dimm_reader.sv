`timescale 1ns/1ps
// dotprod_dimm_reader: the read side of one DIMM d (comp_clk) for one job.
//   Issuer: walks the 4 KiB pages of A and of B that lie on this DIMM, in page order per vector, one burst per page
//   (1..32 beats, never across the page), alternating A and B burst by burst; a burst of vector V is issued only when
//   V's beat FIFO on this DIMM has room for it counting the beats already in flight (credits: FIFO_BEATS per vector,
//   reserved at issue, returned one per beat the consumer pops). A vector with no room or no beats left never blocks
//   the other's burst.
//   Cursors are flat beat indexes (flat byte address / 128; flat X[12] = beat[5] is the DIMM): a vector's cursor on
//   this DIMM starts at its first beat if that beat's page is on this DIMM, else at the start of its next page; after
//   a burst it moves to the start of the page two pages on (this DIMM's next page of the vector), or to the vector's
//   end when the burst reached it. The vector is done on this DIMM once its cursor reaches its end (first beat + NB). The DIMM byte address of flat beat
//   c is {1'b0, c[24:6], c[4:0], 7'b0} (flat {X[31:13], X[11:0]}).
//   Commands go to a vulcan_ddr_share client port: c_read held with its address and burst until c_ready.
//   Routing: an in-order tag FIFO {vector, beats} per issued burst routes each returned beat (c_readdatavalid, from
//   ddr_share's registered read data) to FIFO A or B; the beat and its write enables are registered once here.
module dotprod_dimm_reader #(
    parameter int FIFO_BEATS = 512,     // beats of each vector's FIFO on this DIMM (the credit)
    parameter int TAG_AW     = 6        // tag FIFO: 2^TAG_AW bursts in flight at most (2 entries kept free)
) (
    input  wire           clk,
    input  wire           rst,
    input  wire           load,         // a job starts: cursors, ends and credits (no burst issued in that cycle)
    input  wire  [26:0]   cur_a0,
    input  wire  [26:0]   end_a,
    input  wire  [26:0]   cur_b0,
    input  wire  [26:0]   end_b,
    // ddr_share client (reads)
    output logic          c_read,
    output logic [31:0]   c_address,
    output logic [5:0]    c_burstcount,
    input  wire           c_ready,
    input  wire           c_readdatavalid,
    input  wire  [1023:0] c_readdata,
    // the beat FIFOs' write side (registered)
    output logic          wr_a,
    output logic          wr_b,
    output logic [1023:0] wr_data,
    // the consumer's pops of this DIMM's FIFOs (credit returns)
    input  wire           pop_a,
    input  wire           pop_b
);
    localparam int            TAG_D    = 1 << TAG_AW;
    localparam logic [9:0]    CREDITS  = 10'(FIFO_BEATS);
    localparam logic [TAG_AW:0] TAG_LIM = (TAG_AW + 1)'(TAG_D - 2);

    // {ok, len, next cursor}: the next burst from cursor cur towards end e (ok = 0: no beat left). The cursor after it
    // is the vector's end when the burst ends the vector (no beat left there), else the start of the page two pages
    // on (this DIMM's next page): computed beside the length, so the issue path holds no adder.
    function automatic logic [33:0] next_burst(input logic [26:0] cur, input logic [26:0] e);
        logic [27:0] rem;
        logic [5:0]  pg;
        logic        tail;
        logic [26:0] nxt;
        logic [33:0] r;
        rem  = {1'b0, e} - {1'b0, cur};
        pg   = 6'd32 - {1'b0, cur[4:0]};
        tail = (rem < {22'd0, pg});
        nxt  = tail ? e : {cur[26:5] + 22'd2, 5'd0};
        if (rem[27] || (rem == 28'd0)) r = {1'b0, 6'd0, nxt};
        else if (tail)                 r = {1'b1, rem[5:0], nxt};
        else                           r = {1'b1, pg, nxt};
        next_burst = r;
    endfunction

    logic [26:0] cur_a, cur_b, end_a_q, end_b_q;
    logic [5:0]  len_a_q, len_b_q;
    logic [26:0] nxt_a_q, nxt_b_q;          // the cursor after the burst len_*_q
    logic        ok_a_q, ok_b_q;
    logic        stale_a, stale_b;          // the cursor moved at the last edge: len_*_q is not yet its own
    logic [9:0]  cr_a, cr_b;                // credits (0 .. FIFO_BEATS)
    logic        pop_a_q, pop_b_q;
    logic        last_b;                    // the last burst issued was B's

    logic [TAG_AW:0] t_wp, t_rp, t_cnt;
    logic [6:0]      t_mem [0:TAG_D-1];     // {vector (1: B), beats}
    logic [6:0]      t_head_q;
    logic [5:0]      bq;                    // beats of the head burst already returned

    wire [33:0] nb_a = next_burst(cur_a, end_a_q);
    wire [33:0] nb_b = next_burst(cur_b, end_b_q);

    wire        accept   = c_read && c_ready;
    wire        cmd_free = !c_read || accept;
    wire        tag_room = (t_cnt < TAG_LIM);
    wire        can_a    = ok_a_q && !stale_a && (cr_a >= {4'd0, len_a_q}) && tag_room;
    wire        can_b    = ok_b_q && !stale_b && (cr_b >= {4'd0, len_b_q}) && tag_room;
    wire        pick_b   = can_b && (!can_a || !last_b);
    wire        issue    = !load && cmd_free && (can_a || can_b);
    wire [5:0]  ilen     = pick_b ? len_b_q : len_a_q;
    wire [26:0] icur     = pick_b ? cur_b : cur_a;
    wire        iss_a    = issue && !pick_b;
    wire        iss_b    = issue && pick_b;

    always_ff @(posedge clk) begin
        if (rst) begin
            cur_a <= '0; cur_b <= '0; end_a_q <= '0; end_b_q <= '0;
            len_a_q <= '0; len_b_q <= '0; ok_a_q <= 1'b0; ok_b_q <= 1'b0; nxt_a_q <= '0; nxt_b_q <= '0;
            stale_a <= 1'b1; stale_b <= 1'b1;
            cr_a <= CREDITS; cr_b <= CREDITS;
            pop_a_q <= 1'b0; pop_b_q <= 1'b0;
            last_b <= 1'b1;
            c_read <= 1'b0; c_address <= '0; c_burstcount <= 6'd1;
        end else begin
            pop_a_q <= pop_a;
            pop_b_q <= pop_b;
            {ok_a_q, len_a_q, nxt_a_q} <= nb_a;
            {ok_b_q, len_b_q, nxt_b_q} <= nb_b;
            stale_a <= iss_a;
            stale_b <= iss_b;
            if (load) begin
                cur_a   <= cur_a0;  end_a_q <= end_a;
                cur_b   <= cur_b0;  end_b_q <= end_b;
                cr_a    <= CREDITS; cr_b    <= CREDITS;
                stale_a <= 1'b1;    stale_b <= 1'b1;
                last_b  <= 1'b1;
            end else begin
                cr_a <= cr_a + {9'd0, pop_a_q} - (iss_a ? {4'd0, len_a_q} : 10'd0);
                cr_b <= cr_b + {9'd0, pop_b_q} - (iss_b ? {4'd0, len_b_q} : 10'd0);
                if (iss_a) cur_a <= nxt_a_q;
                if (iss_b) cur_b <= nxt_b_q;
                if (issue) last_b <= pick_b;
            end
            if (issue) begin
                c_read       <= 1'b1;
                c_address    <= {1'b0, icur[24:6], icur[4:0], 7'd0};
                c_burstcount <= ilen;
            end else if (accept) begin
                c_read <= 1'b0;
            end
        end
    end

    // ---- tag FIFO and routing of the returned beats
    wire [5:0]        h_len  = t_head_q[5:0];
    wire              h_vec  = t_head_q[6];
    wire              t_pop  = c_readdatavalid && ((bq + 6'd1) == h_len);
    wire [TAG_AW:0]   t_rp_n = t_rp + {{TAG_AW{1'b0}}, t_pop};

    // An entry is written at least one DDR round trip before its first beat returns, so the head read every cycle
    // at the next read address always holds it by then.
    always_ff @(posedge clk) begin
        if (issue) t_mem[t_wp[TAG_AW-1:0]] <= {pick_b, ilen};
        t_head_q <= t_mem[t_rp_n[TAG_AW-1:0]];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            t_wp <= '0; t_rp <= '0; t_cnt <= '0; bq <= '0;
            wr_a <= 1'b0; wr_b <= 1'b0;
        end else begin
            if (issue) t_wp <= t_wp + 1'b1;
            t_rp  <= t_rp_n;
            t_cnt <= t_cnt + {{TAG_AW{1'b0}}, issue} - {{TAG_AW{1'b0}}, t_pop};
            if (c_readdatavalid) bq <= t_pop ? 6'd0 : bq + 6'd1;
            wr_a <= c_readdatavalid && !h_vec;
            wr_b <= c_readdatavalid && h_vec;
        end
    end

    (* altera_attribute = "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF; -name DONT_MERGE_REGISTER ON" *)
    logic [1023:0] wr_data_q;
    always_ff @(posedge clk) wr_data_q <= c_readdata;
    assign wr_data = wr_data_q;
endmodule
