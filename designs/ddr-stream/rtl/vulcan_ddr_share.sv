`timescale 1ns/1ps
// vulcan_ddr_share: N clients share one ddr_stream DIMM port (1024-bit Avalon-MM in comp_clk). One instance per DIMM.
//
// Client side (client i, packed vectors): exactly the raw port. read/write/address/burstcount/byteenable/writedata
// in; ready (waitrequest_n), readdata (common), readdatavalid out. A read, or a write beat, is accepted in a cycle where
// read|write and ready are both high; a client holds its command until accepted. ready is a register (a grant
// computed in the previous cycle); it may be high while the client is idle and may drop while it waits.
//
// Responses: in request order per client, one register stage, no back-pressure (as on the port). A client never has
// more than MAX_OUT[i] wide beats of reads outstanding: a read that would exceed it is not granted.
//
// Arbitration, at command boundaries (a read, or a whole write burst):
//   * a write burst is never interleaved: after its first beat only its client is granted until the last beat;
//   * latency class (PRIO[i] = 1) before bandwidth class (PRIO[i] = 0); round-robin within each class;
//   * after LAT_BEATS latency-class beats while a bandwidth-class client waits, the bandwidth client gets one command.
// Ordering across clients: commands reach the port in the order they were accepted here, and the port is in order, so
// a write accepted before another client's read is observed by that read.
//
// Request path: the accepted command goes through a 2-entry output buffer whose head drives the port (registers);
// grants are issued only when the buffer will have room, using the shell's amm_ready (a register) and this cycle's
// acceptance, so one client can be accepted every cycle. Read routing: an in-order FIFO of {client, burst} per accepted
// read (RTE_AW = 7: up to 128 read commands in flight; at least 128 beats, more than the 48 the EMIF's full rate
// needs).
module vulcan_ddr_share #(
    parameter int             N         = 4,
    parameter logic [7:0]     WR_MASK   = 8'hFF,             // clients that may write (bit i)
    parameter logic [7:0]     PRIO      = 8'h00,             // 1 = latency class
    parameter logic [127:0]   MAX_OUT   = {8{16'd128}},      // 16 bits per client: read beats outstanding, >= 32
    parameter int             LAT_BEATS = 64,
    parameter int             RTE_AW    = 7
) (
    input  logic              clk,
    input  logic              rst,

    input  logic [N-1:0]      c_read,
    input  logic [N-1:0]      c_write,
    input  logic [N*32-1:0]   c_address,
    input  logic [N*6-1:0]    c_burstcount,
    input  logic [N*128-1:0]  c_byteenable,
    input  logic [N*1024-1:0] c_writedata,
    output logic [N-1:0]      c_ready,
    output logic [1023:0]     c_readdata,
    output logic [N-1:0]      c_readdatavalid,

    output logic [N*64-1:0]   cnt_rd_beats,    // read beats delivered
    output logic [N*64-1:0]   cnt_wr_beats,    // write beats accepted
    output logic [N*64-1:0]   cnt_rd_cmds,     // read commands accepted
    output logic [N*64-1:0]   cnt_wait,        // cycles with a command presented and not ready
    output logic [N*16-1:0]   cnt_max_out,     // most read beats outstanding

    input  logic              amm_ready,
    output logic              amm_read,
    output logic              amm_write,
    output logic [31:0]       amm_address,
    output logic [5:0]        amm_burstcount,
    output logic [127:0]      amm_byteenable,
    output logic [1023:0]     amm_writedata,
    input  logic [1023:0]     amm_readdata,
    input  logic              amm_readdatavalid
);
    localparam int IW = (N > 1) ? $clog2(N) : 1;
    localparam int RTE_DEPTH = 1 << RTE_AW;
    localparam logic [RTE_AW:0] RTE_LIMIT = RTE_DEPTH - 2;
    localparam logic [15:0] LAT_LIMIT = LAT_BEATS;

    typedef struct packed {
        logic          rd;
        logic          wr;
        logic [31:0]   addr;
        logic [5:0]    burst;
        logic [127:0]  be;
        logic [1023:0] data;
    } cmd_t;

    // ------------------------------------------------------------------------------------------ client views
    // packed arrays: sv2v lists what a combinational process reads in its event control, and Yosys
    // does not take an unpacked array there
    logic [N-1:0][5:0]  bc;       // burst, 0 -> 1
    logic [N-1:0][15:0] max_out;
    always_comb begin
        for (int i = 0; i < N; i++) begin
            bc[i] = (c_burstcount[6*i +: 6] == 6'd0) ? 6'd1 : c_burstcount[6*i +: 6];
            max_out[i] = MAX_OUT[16*i +: 16];
        end
    end

    (* maxfan = 64, dont_merge *) logic [N-1:0] grant_q;
    assign c_ready = grant_q;
    wire [N-1:0] req    = c_read | (c_write & WR_MASK[N-1:0]);
    wire [N-1:0] accept = grant_q & req;
    wire         acc_any = |accept;

    // the accepted command (grant_q is one-hot, so this is a plain mux on a registered select)
    cmd_t in_cmd;
    logic [IW-1:0] acc_id;
    always_comb begin
        in_cmd = '0;
        acc_id = '0;
        for (int i = 0; i < N; i++) begin
            if (grant_q[i]) begin
                acc_id       = IW'(i);
                in_cmd.rd    = c_read[i];
                in_cmd.wr    = c_write[i] && !c_read[i];
                in_cmd.addr  = c_address[32*i +: 32];
                in_cmd.burst = bc[i];
                if (WR_MASK[i]) begin
                    in_cmd.be   = c_byteenable[128*i +: 128];
                    in_cmd.data = c_writedata[1024*i +: 1024];
                end
            end
        end
    end
    wire acc_rd = acc_any && in_cmd.rd;
    wire acc_wr = acc_any && in_cmd.wr;

    // ------------------------------------------------------------------------------------------ output buffer
    cmd_t e0_q, e1_q;
    logic e0_v, e1_v;
    wire  pop = e0_v && amm_ready;
    wire [1:0] cnt_now  = {1'b0, e0_v} + {1'b0, e1_v};
    wire [1:0] cnt_next = cnt_now + {1'b0, acc_any} - {1'b0, pop};

    always_ff @(posedge clk) begin
        if (pop) begin
            if (e1_v) e0_q <= e1_q;
            else if (acc_any) e0_q <= in_cmd;
            if (e1_v && acc_any) e1_q <= in_cmd;
        end else if (acc_any) begin
            if (!e0_v) e0_q <= in_cmd;
            else e1_q <= in_cmd;
        end
    end
    always_ff @(posedge clk) begin
        if (rst) begin
            e0_v <= 1'b0;
            e1_v <= 1'b0;
        end else begin
            case ({cnt_next})
                2'd0: begin e0_v <= 1'b0; e1_v <= 1'b0; end
                2'd1: begin e0_v <= 1'b1; e1_v <= 1'b0; end
                default: begin e0_v <= 1'b1; e1_v <= 1'b1; end
            endcase
        end
    end
    assign amm_read       = e0_v && e0_q.rd;
    assign amm_write      = e0_v && e0_q.wr;
    assign amm_address    = e0_q.addr;
    assign amm_burstcount = e0_q.burst;
    assign amm_byteenable = e0_q.be;
    assign amm_writedata  = e0_q.data;

    // ------------------------------------------------------------------------------------------ read routing
    logic [IW+5:0]   rte_mem [0:RTE_DEPTH-1];
    logic [RTE_AW:0] rte_wp, rte_rp, rte_cnt;
    logic [IW+5:0]   rte_head_q;            // registered read of rte_mem[rte_rp]
    logic [5:0]      beat_q;                // beats of the head command already delivered
    wire  [IW-1:0]   head_id    = rte_head_q[IW+5:6];
    wire  [5:0]      head_burst = rte_head_q[5:0];
    wire             rte_pop    = amm_readdatavalid && (beat_q + 6'd1 == head_burst);
    wire  [RTE_AW:0] rte_rp_next  = rte_rp + {{RTE_AW{1'b0}}, rte_pop};
    wire  [RTE_AW:0] rte_cnt_next = rte_cnt + {{RTE_AW{1'b0}}, acc_rd} - {{RTE_AW{1'b0}}, rte_pop};

    // A routing entry is written at least one EMIF round trip before its first beat returns, so reading the memory
    // at the next head address every cycle always yields a written entry by the time it is used.
    always_ff @(posedge clk) begin
        if (acc_rd) rte_mem[rte_wp[RTE_AW-1:0]] <= {acc_id, in_cmd.burst};
        rte_head_q <= rte_mem[rte_rp_next[RTE_AW-1:0]];
    end
    always_ff @(posedge clk) begin
        if (rst) begin
            rte_wp  <= '0;
            rte_rp  <= '0;
            rte_cnt <= '0;
            beat_q  <= '0;
        end else begin
            if (acc_rd) rte_wp <= rte_wp + 1'b1;
            rte_rp  <= rte_rp_next;
            rte_cnt <= rte_cnt_next;
            if (amm_readdatavalid) beat_q <= rte_pop ? 6'd0 : beat_q + 6'd1;
        end
    end

    // The response register delays a beat by a cycle, so the shell's last beat before comp_reset would surface in
    // the first reset cycle: the output is masked by the reset, as on the raw port (no readdatavalid in reset).
    logic [N-1:0] rv_q;
    always_ff @(posedge clk) c_readdata <= amm_readdata;
    always_ff @(posedge clk) begin
        if (rst) rv_q <= '0;
        else for (int i = 0; i < N; i++) rv_q[i] <= amm_readdatavalid && (head_id == IW'(i));
    end
    assign c_readdatavalid = rst ? '0 : rv_q;

    // ------------------------------------------------------------------------------------------ per-client state
    // Read credit is kept as registered room (MAX_OUT minus beats outstanding). A beat is given back when it is
    // delivered (c_readdatavalid, a register), so the credit lags one cycle: conservative, and it keeps the routing
    // memory's output out of the grant logic. room_m32_q is room - 32 (signed), for a client whose next command is
    // not known yet.
    logic [15:0]        out_q   [0:N-1];  // read beats outstanding (for the counter)
    logic signed [17:0] room_q  [0:N-1];
    logic signed [17:0] room_m32_q [0:N-1];
    logic [N-1:0][17:0] room_n;   // signed: read through $signed()
    logic [5:0]         wrem_q  [0:N-1];  // beats left in the client's write burst after the accepted ones
    logic [N-1:0][5:0]  wrem_n;
    logic               rte_ok_q;         // the routing FIFO can take this cycle's and next cycle's read
    logic [N-1:0]       elig;
    logic [N-1:0]       credit32;         // room for a 32-beat read next cycle, after anything accepted now
    always_comb begin
        for (int i = 0; i < N; i++) begin
            room_n[i] = room_q[i] - ((accept[i] && in_cmd.rd) ? 18'(bc[i]) : 18'sd0) + 18'(c_readdatavalid[i]);
            wrem_n[i] = wrem_q[i];
            if (accept[i] && in_cmd.wr) wrem_n[i] = (wrem_q[i] == 6'd0) ? bc[i] - 6'd1 : wrem_q[i] - 6'd1;
            credit32[i] = rte_ok_q && ((accept[i] && in_cmd.rd) ? (room_m32_q[i] >= $signed({12'b0, bc[i]}))
                                                                : (room_m32_q[i] >= 18'sd0));
            // Eligible for a grant next cycle. A client accepted now presents an unknown command next: room for a
            // 32-beat read after this one. A client still waiting presents the same command next (it must hold it).
            if (accept[i])
                elig[i] = credit32[i];
            else if (c_read[i])
                elig[i] = rte_ok_q && (room_q[i] >= $signed({12'b0, bc[i]}));
            else
                elig[i] = c_write[i] && WR_MASK[i];
        end
    end

    // ------------------------------------------------------------------------------------------ arbitration
    logic [N-1:0]  lock_n;                // the client in the middle of a write burst (one-hot or 0)
    logic          locked;
    logic [N-1:0]  cand, lat_cand, bw_cand, grant_n;
    logic [IW-1:0] rr_lat_q, rr_bw_q;
    logic [15:0]   lat_beats_q;
    logic [N-1:0]  last_q;

    // A pre-issued grant for an idle client needs read credit for a 32-beat read.
    function automatic logic [N-1:0] elig_idle(input logic [N-1:0] who);
        logic [N-1:0] e;
        for (int i = 0; i < N; i++)
            e[i] = who[i] && credit32[i];
        return e;
    endfunction

    function automatic logic [N-1:0] rr_pick(input logic [N-1:0] c, input logic [IW-1:0] last);
        logic [N-1:0] g;
        logic         found;
        int           k;
        g = '0;
        found = 1'b0;
        for (int s = 1; s <= N; s++) begin
            k = (int'(last) + s) % N;
            if (!found && c[k]) begin
                g[k] = 1'b1;
                found = 1'b1;
            end
        end
        return g;
    endfunction

    // Round robin: a class's pointer is its client granted last, counting the grant in grant_q, so the grant computed
    // while that one is taken already starts after it (one command per client and turn). The pointers and g_bw come
    // from registers only, so they reach rr_pick well before the candidates do.
    wire           g_lat  = (grant_q & PRIO[N-1:0]) != '0;
    wire           g_bw   = (grant_q & ~PRIO[N-1:0]) != '0;
    wire [IW-1:0]  ptr_lat = g_lat ? acc_id : rr_lat_q;
    wire [IW-1:0]  ptr_bw  = g_bw ? acc_id : rr_bw_q;

    always_comb begin
        for (int i = 0; i < N; i++) lock_n[i] = (wrem_n[i] != 6'd0);
        locked   = |lock_n;
        cand     = req & elig;
        lat_cand = cand & PRIO[N-1:0];
        bw_cand  = cand & ~PRIO[N-1:0];
        if (cnt_next == 2'd2) grant_n = '0;                                   // no room for another command
        else if (locked) grant_n = lock_n;                                    // finish the write burst first
        // after LAT_BEATS latency-class beats one bandwidth-class command; a bandwidth grant in grant_q is that one
        else if (lat_cand != '0 && !(bw_cand != '0 && lat_beats_q >= LAT_LIMIT && !g_bw))
            grant_n = rr_pick(lat_cand, ptr_lat);
        else if (bw_cand != '0) grant_n = rr_pick(bw_cand, ptr_bw);
        else grant_n = last_q & elig_idle(last_q);                            // keep the last grant while idle
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            grant_q     <= '0;
            last_q      <= '0;
            rr_lat_q    <= '0;
            rr_bw_q     <= '0;
            lat_beats_q <= '0;
            rte_ok_q    <= 1'b1;
            for (int i = 0; i < N; i++) begin
                out_q[i]      <= '0;
                room_q[i]     <= 18'(max_out[i]);
                room_m32_q[i] <= 18'(max_out[i]) - 18'sd32;
                wrem_q[i]     <= '0;
            end
        end else begin
            grant_q  <= grant_n;
            rr_lat_q <= ptr_lat;
            rr_bw_q  <= ptr_bw;
            rte_ok_q <= (rte_cnt_next <= RTE_LIMIT - 1'b1);
            if (grant_n != '0) last_q <= grant_n;
            for (int i = 0; i < N; i++) begin
                out_q[i]      <= out_q[i] + ((accept[i] && in_cmd.rd) ? {10'd0, bc[i]} : 16'd0)
                               - {15'd0, c_readdatavalid[i]};
                room_q[i]     <= $signed(room_n[i]);
                room_m32_q[i] <= $signed(room_n[i]) - 18'sd32;
                wrem_q[i]     <= wrem_n[i];
            end
            if (acc_any) begin
                if (!PRIO[acc_id]) lat_beats_q <= '0;
                else if ((req & ~PRIO[N-1:0] & ~accept) != '0)
                    lat_beats_q <= lat_beats_q + (in_cmd.rd ? {10'd0, in_cmd.burst} : 16'd1);
            end
        end
    end

    // ------------------------------------------------------------------------------------------ counters
    always_ff @(posedge clk) begin
        if (rst) begin
            cnt_rd_beats <= '0;
            cnt_wr_beats <= '0;
            cnt_rd_cmds  <= '0;
            cnt_wait     <= '0;
            cnt_max_out  <= '0;
        end else begin
            for (int i = 0; i < N; i++) begin
                if (c_readdatavalid[i]) cnt_rd_beats[64*i +: 64] <= cnt_rd_beats[64*i +: 64] + 64'd1;
                if (accept[i] && in_cmd.wr) cnt_wr_beats[64*i +: 64] <= cnt_wr_beats[64*i +: 64] + 64'd1;
                if (accept[i] && in_cmd.rd) cnt_rd_cmds[64*i +: 64] <= cnt_rd_cmds[64*i +: 64] + 64'd1;
                if (req[i] && !grant_q[i]) cnt_wait[64*i +: 64] <= cnt_wait[64*i +: 64] + 64'd1;
                if (out_q[i] > cnt_max_out[16*i +: 16]) cnt_max_out[16*i +: 16] <= out_q[i];
            end
        end
    end
endmodule
