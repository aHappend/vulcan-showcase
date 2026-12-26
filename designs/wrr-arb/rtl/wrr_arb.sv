// wrr_arb: 8-way weighted round-robin arbiter behind the softreg register bus (order 20261226-3b74ef).
// spec/architecture.md is the contract of this module; notes/design.md derives every cycle of it.
//
// Register bus: a write takes effect at the edge it is sampled at; a read sampled at edge T returns the state before
// edge T and is answered at edge T+2 (reg_rvalid high for the one cycle after edge T+2): read stage 1 at T (snapshot of
// the registers, the RAM read), stage 2 at T+1 (select), stage 3 at T+2 (the output registers).
//
// A run (START accepted at edge S, LEN beats): beat k is fetched from REQ at edge S+1+k (word k/8), its byte is
// registered at S+2+k, arbitrated at S+3+k and its grant written (in its 64-bit word) at S+4+k. The last beat's write
// is at S+3+LEN, which is the completion edge D: O = D - S - LEN = 3, a constant.
module wrr_arb (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         reg_read,
    input  wire         reg_write,
    input  wire  [17:0] reg_addr,
    input  wire  [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h5752_5241_5242_0001;
    localparam int          MAX_LEN  = 4096;

    // ------------------------------------------------------------------ address decode
    wire a_id     = (reg_addr == 18'd0);
    wire a_ctrl   = (reg_addr == 18'd1);
    wire a_status = (reg_addr == 18'd2);
    wire a_len    = (reg_addr == 18'd3);
    wire a_wts    = (reg_addr == 18'd4);
    wire a_runcnt = (reg_addr == 18'd5);
    wire a_lastg  = (reg_addr == 18'd6);
    wire a_req    = (reg_addr[17:9] == 9'h008);   // 0x1000 .. 0x11FF
    wire a_grant  = (reg_addr[17:9] == 9'h010);   // 0x2000 .. 0x21FF

    // ------------------------------------------------------------------ registers
    logic        busy_q, done_q, err_q;
    logic [12:0] len_q;
    logic [31:0] wts_q;
    logic [63:0] runcnt_q;
    logic [12:0] lastg_q;

    // writes sampled at this edge, outside BUSY (spec §4: BUSY = the value before the edge)
    wire wr_ok     = reg_write && !busy_q;
    wire start_req = wr_ok && a_ctrl && reg_wdata[0];
    wire len_bad   = (len_q == 13'd0) || (len_q > 13'(MAX_LEN));
    wire start_acc = start_req && !len_bad;
    wire start_rej = start_req && len_bad;
    wire req_we    = rst_n && wr_ok && a_req;

    // ------------------------------------------------------------------ run pipeline state
    // fetch counter: beats whose REQ word read has been issued (0 .. LEN)
    logic [12:0] fcnt_q;
    // stage 1 (edge S+1+k): the REQ RAM read of word k/8; beat index registered beside it
    logic        s1_v, s1_last;
    logic [11:0] s1_k;
    // stage 2 (edge S+2+k): the request byte of beat k
    logic        s2_v, s2_last;
    logic [11:0] s2_k;
    logic [7:0]  s2_r;
    // stage 3 (edge S+3+k): the arbiter's grant of beat k
    logic        s3_v, s3_last;
    logic [11:0] s3_k;
    logic [7:0]  s3_g;
    // arbiter state (spec §6)
    logic        has_q;
    logic [2:0]  h_q, s_q;
    logic [3:0]  c_q;
    // grant word being assembled, and the count of beats with a grant
    logic [63:0] acc_q;
    logic [12:0] gcnt_q;

    // REQ RAM: host writes (idle), read port shared: the unit's word while BUSY, the host's address otherwise
    logic [63:0] req_q;
    wire  [8:0]  req_raddr = busy_q ? fcnt_q[11:3] : reg_addr[8:0];
    wrr_ram #(.W(64), .DEPTH(512), .AW(9)) u_req (
        .clk(clk), .we(req_we), .waddr(reg_addr[8:0]), .wdata(reg_wdata),
        .raddr(req_raddr), .q(req_q));

    // GRANT RAM: the unit writes (stage 4), the host reads
    logic [63:0] grant_q;
    // the word with beat k's grant in its byte; bytes after the last beat of the run stay 0 (acc_q cleared per word)
    wire  [63:0] acc_next = acc_q | ({56'd0, s3_g} << {s3_k[2:0], 3'b000});
    wire         g_we     = rst_n && s3_v && ((s3_k[2:0] == 3'd7) || s3_last);
    wrr_ram #(.W(64), .DEPTH(512), .AW(9)) u_grant (
        .clk(clk), .we(g_we), .waddr(s3_k[11:3]), .wdata(acc_next),
        .raddr(reg_addr[8:0]), .q(grant_q));

    wire [12:0] gcnt_next = gcnt_q + {12'd0, (s3_v && (s3_g != 8'd0))};
    wire        finish    = s3_v && s3_last;   // this edge is the completion edge D

    // ------------------------------------------------------------------ arbiter (combinational, spec §6)
    logic [3:0] w_arr [0:7];
    logic [7:0] valid;
    always_comb begin
        for (int i = 0; i < 8; i++) begin
            w_arr[i] = wts_q[4*i +: 4];
            valid[i] = s2_r[i] && (w_arr[i] != 4'd0);
        end
    end

    wire        hold   = has_q && valid[h_q] && (c_q < w_arr[h_q]);
    wire [2:0]  srch   = has_q ? (h_q + 3'd1) : s_q;
    wire [15:0] vv     = {valid, valid};
    wire [7:0]  vrot   = 8'(vv >> srch);   // vrot[p] = valid[(srch + p) mod 8]
    logic       found;
    logic [2:0] pidx;
    always_comb begin
        found = 1'b0;
        pidx  = 3'd0;
        for (int p = 7; p >= 0; p--) begin
            if (vrot[p]) begin
                found = 1'b1;
                pidx  = 3'(p);
            end
        end
    end
    wire [2:0]  jsel   = srch + pidx;
    wire [7:0]  g_vec  = hold ? (8'd1 << h_q) : (found ? (8'd1 << jsel) : 8'd0);

    // ------------------------------------------------------------------ control and run pipeline
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            busy_q   <= 1'b0;
            done_q   <= 1'b0;
            err_q    <= 1'b0;
            len_q    <= 13'd0;
            wts_q    <= 32'd0;
            runcnt_q <= 64'd0;
            lastg_q  <= 13'd0;
            fcnt_q   <= 13'd0;
            s1_v     <= 1'b0;
            s1_last  <= 1'b0;
            s1_k     <= 12'd0;
            s2_v     <= 1'b0;
            s2_last  <= 1'b0;
            s2_k     <= 12'd0;
            s2_r     <= 8'd0;
            s3_v     <= 1'b0;
            s3_last  <= 1'b0;
            s3_k     <= 12'd0;
            s3_g     <= 8'd0;
            has_q    <= 1'b0;
            h_q      <= 3'd0;
            s_q      <= 3'd0;
            c_q      <= 4'd0;
            acc_q    <= 64'd0;
            gcnt_q   <= 13'd0;
        end else begin
            // host register writes (idle only)
            if (wr_ok && a_len) len_q <= reg_wdata[12:0];
            if (wr_ok && a_wts) wts_q <= reg_wdata[31:0];

            // stage 1: fetch beat fcnt (its word is read by u_req at this edge)
            s1_v    <= busy_q && (fcnt_q < len_q);
            s1_last <= (fcnt_q == len_q - 13'd1);
            s1_k    <= fcnt_q[11:0];
            if (busy_q && (fcnt_q < len_q)) fcnt_q <= fcnt_q + 13'd1;

            // stage 2: the beat's request byte
            s2_v    <= s1_v;
            s2_last <= s1_last;
            s2_k    <= s1_k;
            s2_r    <= req_q[{s1_k[2:0], 3'b000} +: 8];

            // stage 3: arbitrate
            s3_v    <= s2_v;
            s3_last <= s2_last;
            s3_k    <= s2_k;
            s3_g    <= s2_v ? g_vec : 8'd0;
            if (s2_v) begin
                if (hold) begin
                    c_q <= c_q + 4'd1;
                end else if (found) begin
                    has_q <= 1'b1;
                    h_q   <= jsel;
                    c_q   <= 4'd1;
                end else if (has_q) begin
                    has_q <= 1'b0;
                    s_q   <= h_q + 3'd1;
                end
            end

            // stage 4: assemble and write the grant word, count the granted beats
            if (s3_v) begin
                acc_q  <= g_we ? 64'd0 : acc_next;
                gcnt_q <= gcnt_next;
            end

            // completion edge D
            if (finish) begin
                busy_q   <= 1'b0;
                done_q   <= 1'b1;
                runcnt_q <= runcnt_q + 64'd1;
                lastg_q  <= gcnt_next;
            end

            // START (never at the same edge as finish: finish implies busy_q, which blocks start_req)
            if (start_rej) begin
                err_q <= 1'b1;
            end
            if (start_acc) begin
                busy_q <= 1'b1;
                done_q <= 1'b0;
                err_q  <= 1'b0;
                fcnt_q <= 13'd0;
                has_q  <= 1'b0;
                s_q    <= 3'd0;
                acc_q  <= 64'd0;
                gcnt_q <= 13'd0;
            end
        end
    end

    // ------------------------------------------------------------------ read path (L = 2)
    logic        rd1_v, rd1_req, rd1_grant;
    logic [63:0] rd1_val;
    logic        rd2_v;
    logic [63:0] rd2_val;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rd1_v      <= 1'b0;
            rd1_req    <= 1'b0;
            rd1_grant  <= 1'b0;
            rd1_val    <= 64'd0;
            rd2_v      <= 1'b0;
            rd2_val    <= 64'd0;
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            // stage 1 (edge T): snapshot of the state before T; the RAMs read reg_addr at this edge
            rd1_v     <= reg_read;
            rd1_req   <= a_req && !busy_q;
            rd1_grant <= a_grant && !busy_q;
            case (1'b1)
                a_id:     rd1_val <= ID_VALUE;
                a_status: rd1_val <= {61'd0, err_q, done_q, busy_q};
                a_len:    rd1_val <= {51'd0, len_q};
                a_wts:    rd1_val <= {32'd0, wts_q};
                a_runcnt: rd1_val <= runcnt_q;
                a_lastg:  rd1_val <= {51'd0, lastg_q};
                default:  rd1_val <= 64'd0;   // CTRL, REQ/GRANT windows (taken below), undefined indexes
            endcase
            // stage 2 (edge T+1): select
            rd2_v   <= rd1_v;
            rd2_val <= rd1_req ? req_q : (rd1_grant ? grant_q : rd1_val);
            // stage 3 (edge T+2): the answer
            reg_rvalid <= rd2_v;
            reg_rdata  <= rd2_val;
        end
    end
endmodule
