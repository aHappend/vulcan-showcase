`timescale 1ns/1ps
// dot_dimm: everything of one DIMM's reads (spec §6, §7): the page cursors and credits of vector A and B on it
// (dot_stream), the read issuer (one command register, round robin between A and B), the return-order tag FIFO
// that names each returning beat's vector, the input register of the read data, and the two beat FIFOs (A, B).
//   Issuer: when the command register is empty, a stream whose burst has its credit is picked (round robin), its
//   command registered and its tag {vector, burstcount-1} pushed; the command is held until cmd_ready. One command
//   per two cycles at most (no pick in the cycle a command is accepted), each up to 32 beats.
//   Return: the beats of each command come back in command order (Avalon-MM); head_q is the oldest tag, registered,
//   reloaded every cycle (a tag is written at the pick edge, its first beat comes 2 edges later at the earliest).
//   Read data: registered (rd_q, vec_q, rv_q) and then written into the FIFO of its vector.
module dot_dimm (
    input  wire           clk,
    input  wire           rst,
    input  wire           run,          // a job runs (for the diagnostics)
    input  wire           load,         // job setup: start cursors and credits
    input  wire  [24:0]   a_cur0,
    input  wire           a_act0,
    input  wire  [24:0]   a_bl,
    input  wire  [24:0]   b_cur0,
    input  wire           b_act0,
    input  wire  [24:0]   b_bl,
    // read command to the port
    output logic          cmd_valid,
    output logic [31:0]   cmd_addr,
    output logic [5:0]    cmd_len,
    input  wire           cmd_ready,
    // read data from the port
    input  wire           rdv,
    input  wire  [1023:0] rdata,
    // beat FIFOs to the data path
    output wire           a_valid,
    output wire  [1023:0] a_data,
    input  wire           a_ack,
    output wire           b_valid,
    output wire  [1023:0] b_data,
    input  wire           b_ack,
    // diagnostics (one cycle each)
    output wire           diag_credit,  // a burst waits for credit
    output wire           diag_idle     // no command, nothing in flight, bursts remain
);
    // ---- streams
    wire        a_want, a_ok, a_active, b_want, b_ok, b_active;
    wire [5:0]  a_len, b_len;
    wire [31:0] a_addr, b_addr;
    logic       rr;                       // 1: prefer B next
    logic [5:0] tag_cnt;
    wire        room  = (tag_cnt < 6'd60);
    wire        free  = !cmd_valid && room;
    wire        pick_a = free && a_ok && (!b_ok || !rr);
    wire        pick_b = free && b_ok && !pick_a;
    wire        push   = pick_a || pick_b;

    dot_stream u_sa (.clk(clk), .rst(rst), .load(load), .init_cur(a_cur0), .init_act(a_act0), .init_bl(a_bl),
        .pick(pick_a), .ret(a_ack && a_valid), .want(a_want), .ok(a_ok), .active(a_active), .len(a_len), .addr(a_addr));
    dot_stream u_sb (.clk(clk), .rst(rst), .load(load), .init_cur(b_cur0), .init_act(b_act0), .init_bl(b_bl),
        .pick(pick_b), .ret(b_ack && b_valid), .want(b_want), .ok(b_ok), .active(b_active), .len(b_len), .addr(b_addr));

    always_ff @(posedge clk) begin
        if (rst) begin
            cmd_valid <= 1'b0; cmd_addr <= '0; cmd_len <= 6'd0; rr <= 1'b0;
        end else begin
            if (cmd_valid && cmd_ready) cmd_valid <= 1'b0;
            if (push) begin
                cmd_valid <= 1'b1;
                cmd_addr  <= pick_a ? a_addr : b_addr;
                cmd_len   <= pick_a ? a_len  : b_len;
                rr        <= pick_a;
            end
        end
    end

    // ---- return-order tags: {vector (1 = B), burstcount - 1}
    logic [5:0] tag_mem [0:63];
    logic [5:0] t_w, t_r, t_r1;
    logic [5:0] head_q;
    logic [4:0] bcnt;
    wire  [5:0] push_len_m1 = (pick_a ? a_len : b_len) - 6'd1;
    wire        pop = rdv && (bcnt == head_q[4:0]);

    always_ff @(posedge clk) begin
        if (push) tag_mem[t_w] <= {pick_b, push_len_m1[4:0]};
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            t_w <= '0; t_r <= '0; t_r1 <= 6'd1; bcnt <= '0; tag_cnt <= '0; head_q <= '0;
        end else begin
            if (push) t_w <= t_w + 6'd1;
            if (pop) begin
                t_r  <= t_r1;
                t_r1 <= t_r1 + 6'd1;
            end
            if (rdv) bcnt <= pop ? 5'd0 : (bcnt + 5'd1);
            tag_cnt <= tag_cnt + {5'd0, push} - {5'd0, pop};
            head_q  <= pop ? tag_mem[t_r1] : tag_mem[t_r];
        end
    end

    // ---- read data: one register stage, then the FIFO of its vector
    logic          rv_q, vec_q;
    logic [1023:0] rd_q;
    always_ff @(posedge clk) begin
        if (rst) begin
            rv_q <= 1'b0; vec_q <= 1'b0;
        end else begin
            rv_q  <= rdv;
            vec_q <= head_q[5];
        end
    end
    always_ff @(posedge clk) rd_q <= rdata;

    dot_beat_fifo u_fa (.clk(clk), .rst(rst), .we(rv_q && !vec_q), .wdata(rd_q),
        .rd_ack(a_ack), .rd_valid(a_valid), .rd_data(a_data));
    dot_beat_fifo u_fb (.clk(clk), .rst(rst), .we(rv_q && vec_q), .wdata(rd_q),
        .rd_ack(b_ack), .rd_valid(b_valid), .rd_data(b_data));

    // ---- diagnostics
    logic [11:0] inflight;                 // beats accepted, not yet returned
    always_ff @(posedge clk) begin
        if (rst) inflight <= '0;
        else     inflight <= inflight + ((cmd_valid && cmd_ready) ? {6'd0, cmd_len} : 12'd0) - {11'd0, rdv};
    end
    wire issue_done = !a_active && !b_active && !cmd_valid;
    assign diag_idle   = run && !issue_done && !cmd_valid && (inflight == 12'd0);
    assign diag_credit = run && !cmd_valid && room && (a_want || b_want) && !(a_ok || b_ok);
endmodule
