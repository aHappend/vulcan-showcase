// prbs_gen: PRBS7/15/23/31 generator and checker, 64 bits a clock, behind the softreg register bus.
// Architecture: spec/architecture.md (the cycle rules of sections 2, 4, 5 and 6 are implemented exactly).
// Micro-architecture: notes/design.md.
//
// Pipeline of a walk accepted at edge t (word i = 0 .. N-1):
//   edge t+1+i  G : word i made from STATE (gw_q, the line value), GEN_WORDS = i+1, STATE advanced,
//                   injection match vector of word i registered (match_q)
//   edge t+2+i  X : xw_q = gw_q xor (XOR of the matched masks); CAP[i] written
//   edge t+3+i  C1: checker: lock / cand / bad / predicted word; error count of the word registered; CAPX[i] written
//   edge t+4+i  C2: ERR_CNT (saturating) and CHK_WORDS
//   completion edge f = (edge of the last word's C2) = t+N+3 (ABORT at a: a+3); busy 0 and done 1 in S(f).
// Register read: reg_read sampled at edge t, answered at edge t+2 with the value of S(t).
module prbs_gen (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h5052_4253_0000_0002;

    localparam logic [17:0] A_ID        = 18'h000;
    localparam logic [17:0] A_GEN_CFG   = 18'h001;
    localparam logic [17:0] A_GEN_SEED  = 18'h002;
    localparam logic [17:0] A_GEN_STATE = 18'h003;
    localparam logic [17:0] A_WALK_N    = 18'h004;
    localparam logic [17:0] A_GEN_WORDS = 18'h005;
    localparam logic [17:0] A_STATUS    = 18'h006;
    localparam logic [17:0] A_CMD       = 18'h007;
    localparam logic [17:0] A_ABORT     = 18'h008;
    localparam logic [17:0] A_CHK_CFG   = 18'h009;
    localparam logic [17:0] A_ERR_CNT   = 18'h00A;
    localparam logic [17:0] A_CHK_WORDS = 18'h00B;
    localparam logic [17:0] A_CAP_COUNT = 18'h00C;
    localparam logic [11:0] PAGE_INJ_K    = 12'h004;  // 0x100 .. 0x13F
    localparam logic [11:0] PAGE_INJ_MASK = 12'h005;  // 0x140 .. 0x17F
    localparam logic [8:0]  PAGE_CAP      = 9'h001;   // 0x200 .. 0x3FF
    localparam logic [8:0]  PAGE_CAPX     = 9'h002;   // 0x400 .. 0x5FF

    // the N-bit mask of polynomial p (0: PRBS7, 1: PRBS15, 2: PRBS23, 3: PRBS31)
    function automatic logic [30:0] nmask(input logic [1:0] p);
        case (p)
            2'd0:    nmask = 31'h0000_007F;
            2'd1:    nmask = 31'h0000_7FFF;
            2'd2:    nmask = 31'h007F_FFFF;
            default: nmask = 31'h7FFF_FFFF;
        endcase
    endfunction

    // population count of 64 bits, as an adder tree
    function automatic logic [6:0] pop64(input logic [63:0] v);
        logic [1:0] l1 [32];
        logic [2:0] l2 [16];
        logic [3:0] l3 [8];
        logic [4:0] l4 [4];
        logic [5:0] l5 [2];
        for (int i = 0; i < 32; i++) l1[i] = {1'b0, v[2*i]} + {1'b0, v[2*i+1]};
        for (int i = 0; i < 16; i++) l2[i] = {1'b0, l1[2*i]} + {1'b0, l1[2*i+1]};
        for (int i = 0; i < 8; i++)  l3[i] = {1'b0, l2[2*i]} + {1'b0, l2[2*i+1]};
        for (int i = 0; i < 4; i++)  l4[i] = {1'b0, l3[2*i]} + {1'b0, l3[2*i+1]};
        for (int i = 0; i < 2; i++)  l5[i] = {1'b0, l4[2*i]} + {1'b0, l4[2*i+1]};
        return {1'b0, l5[0]} + {1'b0, l5[1]};
    endfunction

    // ------------------------------------------------------------------------------------------ registers
    // generator
    logic [1:0]  gen_p;
    logic [30:0] gen_seed;
    logic [30:0] state;        // bits above the polynomial's N are 0
    logic [31:0] walk_n;       // N of the last accepted walk
    logic [31:0] walk_last;    // N - 1
    logic [31:0] gen_words;
    logic        act;          // words are being made
    logic        busy, done, wr_ignored, aborted;
    logic [9:0]  cap_count;
    // pipeline
    logic        gw_v, xw_v, c1_v, c1_cnt;
    logic [63:0] gw_q, xw_q;
    logic [8:0]  gw_idx, xw_idx;
    logic        gw_lt, xw_lt;  // word index < 512 (captured)
    logic [63:0] match_q;
    logic [6:0]  c1_e;
    // checker
    logic [1:0]  chk_p;
    logic        lock, cand;
    logic [1:0]  bad;
    logic [63:0] pw;           // predicted next word (not inverted)
    logic [31:0] err_cnt, chk_words;
    // injection table (written in g_inj below)
    logic [32:0] inj_k    [64];
    logic [63:0] inj_mask [64];
    // read pipeline
    logic        r1_v, r2_v;
    logic [17:0] r1_a;
    logic [63:0] r2_val;
    logic [1:0]  r2_src;       // 0: r2_val, 1: CAP, 2: CAPX
    logic        r2_gate;      // index < CAP_COUNT
    logic [63:0] cap_q, capx_q;

    // ------------------------------------------------------------------------------------------ write decode
    logic        a_inj_k, a_inj_mask, a_writable, w_walk0, w_ign, w_acc, w_abort, w_resync, w_inj_clear;
    logic [5:0]  w_ent;
    assign a_inj_k    = reg_addr[17:6] == PAGE_INJ_K;
    assign a_inj_mask = reg_addr[17:6] == PAGE_INJ_MASK;
    assign w_ent      = reg_addr[5:0];
    assign a_writable = reg_addr == A_GEN_CFG || reg_addr == A_GEN_SEED || reg_addr == A_WALK_N ||
                        reg_addr == A_CMD || reg_addr == A_CHK_CFG || reg_addr == A_ERR_CNT ||
                        a_inj_k || a_inj_mask;
    assign w_walk0    = reg_addr == A_WALK_N && reg_wdata[31:0] == 32'd0;
    assign w_ign      = reg_write && busy && a_writable && !w_walk0;   // busy is S(e-1)
    assign w_acc      = reg_write && !busy;                              // an accepted write (by address below)
    assign w_abort    = reg_write && reg_addr == A_ABORT;
    assign w_resync   = w_acc && ((reg_addr == A_CMD && reg_wdata[0]) || reg_addr == A_CHK_CFG);
    assign w_inj_clear = w_acc && reg_addr == A_CMD && reg_wdata[3];

    // ------------------------------------------------------------------------------------------ generator datapath
    logic [63:0] g7_w, g15_w, g23_w, g31_w;
    logic [6:0]  g7_n;
    logic [14:0] g15_n;
    logic [22:0] g23_n;
    logic [30:0] g31_n;
    prbs_poly #(.N(7),  .M(6))  u_g7  (.st(state[6:0]),  .w(g7_w),  .nx(g7_n));
    prbs_poly #(.N(15), .M(14)) u_g15 (.st(state[14:0]), .w(g15_w), .nx(g15_n));
    prbs_poly #(.N(23), .M(18)) u_g23 (.st(state[22:0]), .w(g23_w), .nx(g23_n));
    prbs_poly #(.N(31), .M(28)) u_g31 (.st(state[30:0]), .w(g31_w), .nx(g31_n));

    logic [63:0] gen_line;     // the next word on the line (inverted for PRBS15/23/31)
    logic [30:0] gen_next;
    always_comb begin
        case (gen_p)
            2'd0:    begin gen_line = g7_w;    gen_next = {24'd0, g7_n};  end
            2'd1:    begin gen_line = ~g15_w;  gen_next = {16'd0, g15_n}; end
            2'd2:    begin gen_line = ~g23_w;  gen_next = {8'd0,  g23_n}; end
            default: begin gen_line = ~g31_w;  gen_next = g31_n;          end
        endcase
    end

    // injection: entries that match the word being made now (index gen_words), and the merged mask of the
    // word in gw_q
    logic [63:0] match_d;
    logic [63:0] inj_xor;
    always_comb begin
        for (int e = 0; e < 64; e++) match_d[e] = inj_k[e][32] && inj_k[e][31:0] == gen_words;
    end
    // merged mask, bit b: the XOR over the matched entries, as a balanced reduction
    always_comb begin
        logic [63:0] col;
        for (int b = 0; b < 64; b++) begin
            for (int e = 0; e < 64; e++) col[e] = match_q[e] & inj_mask[e][b];
            inj_xor[b] = ^col;
        end
    end

    // ------------------------------------------------------------------------------------------ checker datapath
    logic        c_inv;
    logic [63:0] c_d, c_diff;
    logic        c_eq, c_take_pw, c_tailnz;
    logic [63:0] c_adv_in;
    logic [6:0]  c_e;
    assign c_inv     = chk_p != 2'd0;
    assign c_d       = xw_q ^ {64{c_inv}};
    assign c_diff    = c_d ^ pw;
    assign c_eq      = c_diff == 64'd0;
    assign c_take_pw = lock || (cand && c_eq);
    assign c_adv_in  = c_take_pw ? pw : c_d;
    assign c_e       = pop64(c_diff);

    logic [63:0] k7_w, k15_w, k23_w, k31_w;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [6:0]  k7_n;
    logic [14:0] k15_n;
    logic [22:0] k23_n;
    logic [30:0] k31_n;
    /* verilator lint_on UNUSEDSIGNAL */
    prbs_poly #(.N(7),  .M(6))  u_k7  (.st(c_adv_in[63:57]), .w(k7_w),  .nx(k7_n));
    prbs_poly #(.N(15), .M(14)) u_k15 (.st(c_adv_in[63:49]), .w(k15_w), .nx(k15_n));
    prbs_poly #(.N(23), .M(18)) u_k23 (.st(c_adv_in[63:41]), .w(k23_w), .nx(k23_n));
    prbs_poly #(.N(31), .M(28)) u_k31 (.st(c_adv_in[63:33]), .w(k31_w), .nx(k31_n));

    logic [63:0] c_adv;        // the word predicted after c_adv_in
    always_comb begin
        case (chk_p)
            2'd0:    begin c_adv = k7_w;  c_tailnz = c_d[63:57] != 7'd0;  end
            2'd1:    begin c_adv = k15_w; c_tailnz = c_d[63:49] != 15'd0; end
            2'd2:    begin c_adv = k23_w; c_tailnz = c_d[63:41] != 23'd0; end
            default: begin c_adv = k31_w; c_tailnz = c_d[63:33] != 31'd0; end
        endcase
    end

    logic [32:0] err_sum;
    assign err_sum = {1'b0, err_cnt} + {26'd0, c1_e};

    // ------------------------------------------------------------------------------------------ control
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            gen_p      <= 2'd0;
            gen_seed   <= 31'h7FFF_FFFF;
            state      <= 31'h0000_007F;
            walk_n     <= 32'd0;
            walk_last  <= 32'd0;
            gen_words  <= 32'd0;
            act        <= 1'b0;
            busy       <= 1'b0;
            done       <= 1'b0;
            wr_ignored <= 1'b0;
            aborted    <= 1'b0;
            cap_count  <= 10'd0;
            gw_v       <= 1'b0;
            xw_v       <= 1'b0;
            c1_v       <= 1'b0;
            c1_cnt     <= 1'b0;
            chk_p      <= 2'd0;
            lock       <= 1'b0;
            cand       <= 1'b0;
            bad        <= 2'd0;
            err_cnt    <= 32'd0;
            chk_words  <= 32'd0;
        end else begin
            // G: make a word
            gw_v <= 1'b0;
            if (act) begin
                gw_v      <= 1'b1;
                state     <= gen_next;
                gen_words <= gen_words + 32'd1;
                if (gen_words == walk_last || w_abort) act <= 1'b0;
            end
            // X
            xw_v <= gw_v;
            // C1: the checker
            c1_v   <= xw_v;
            c1_cnt <= 1'b0;
            if (xw_v) begin
                if (!lock) begin
                    if (cand && c_eq) begin
                        lock <= 1'b1;
                        bad  <= 2'd0;
                    end else begin
                        cand <= c_tailnz;
                    end
                end else begin
                    c1_cnt <= 1'b1;
                    if (c_e > 7'd16) begin
                        if (bad == 2'd3) begin
                            lock <= 1'b0;
                            cand <= 1'b0;
                            bad  <= 2'd0;
                        end else begin
                            bad <= bad + 2'd1;
                        end
                    end else begin
                        bad <= 2'd0;
                    end
                end
            end
            // C2: the counters
            if (c1_v && c1_cnt) begin
                err_cnt   <= err_sum[32] ? 32'hFFFF_FFFF : err_sum[31:0];
                chk_words <= chk_words + 32'd1;
            end
            // completion: the last word's C2 is at this edge
            if (busy && !act && !gw_v && !xw_v && c1_v) begin
                busy      <= 1'b0;
                done      <= 1'b1;
                aborted   <= gen_words != walk_n;
                cap_count <= (gen_words[31:9] != 23'd0) ? 10'd512 : gen_words[9:0];
            end
            // register writes (accepted only while not busy, so none meets the pipeline above)
            if (w_ign) wr_ignored <= 1'b1;
            if (w_acc) begin
                case (reg_addr)
                    A_GEN_CFG: begin
                        gen_p <= reg_wdata[1:0];
                        state <= gen_seed & nmask(reg_wdata[1:0]);
                    end
                    A_GEN_SEED: begin
                        gen_seed <= reg_wdata[30:0];
                        state    <= reg_wdata[30:0] & nmask(gen_p);
                    end
                    A_WALK_N: begin
                        if (reg_wdata[31:0] != 32'd0) begin
                            walk_n    <= reg_wdata[31:0];
                            walk_last <= reg_wdata[31:0] - 32'd1;
                            act       <= 1'b1;
                            busy      <= 1'b1;
                            done      <= 1'b0;
                            aborted   <= 1'b0;
                            gen_words <= 32'd0;
                            cap_count <= 10'd0;
                        end
                    end
                    A_CMD: begin
                        if (reg_wdata[1]) begin
                            err_cnt   <= 32'd0;
                            chk_words <= 32'd0;
                        end
                        if (reg_wdata[2]) wr_ignored <= 1'b0;
                    end
                    A_CHK_CFG: chk_p <= reg_wdata[1:0];
                    A_ERR_CNT: err_cnt <= reg_wdata[31:0];
                    default: ;
                endcase
                if (w_resync) begin
                    lock <= 1'b0;
                    cand <= 1'b0;
                    bad  <= 2'd0;
                end
            end
        end
    end

    // datapath registers without reset
    always_ff @(posedge clk) begin
        if (act) begin
            gw_q    <= gen_line;
            gw_idx  <= gen_words[8:0];
            gw_lt   <= gen_words[31:9] == 23'd0;
            match_q <= match_d;
        end
        if (gw_v) begin
            xw_q   <= gw_q ^ inj_xor;
            xw_idx <= gw_idx;
            xw_lt  <= gw_lt;
        end
        if (xw_v) begin
            pw   <= c_adv;
            c1_e <= c_e;
        end
    end

    // injection table: 64 entries of flip-flops
    genvar g;
    generate
        for (g = 0; g < 64; g++) begin : g_inj
            always_ff @(posedge clk) begin
                if (!rst_n || w_inj_clear) begin
                    inj_k[g]    <= 33'd0;
                    inj_mask[g] <= 64'd0;
                end else if (w_acc && a_inj_k && w_ent == 6'(g)) begin
                    inj_k[g] <= reg_wdata[32:0];
                end else if (w_acc && a_inj_mask && w_ent == 6'(g)) begin
                    inj_mask[g] <= reg_wdata;
                end
            end
        end
    endgenerate

    // ------------------------------------------------------------------------------------------ capture RAMs
    (* ramstyle = "M20K" *) logic [63:0] cap_mem  [512];
    (* ramstyle = "M20K" *) logic [63:0] capx_mem [512];
    always_ff @(posedge clk) begin
        if (gw_v && gw_lt) cap_mem[gw_idx] <= gw_q;
        cap_q <= cap_mem[r1_a[8:0]];
    end
    always_ff @(posedge clk) begin
        if (xw_v && xw_lt) capx_mem[xw_idx] <= xw_q;
        capx_q <= capx_mem[r1_a[8:0]];
    end

    // ------------------------------------------------------------------------------------------ register read
    logic [63:0] rmux;
    always_comb begin
        rmux = 64'd0;
        if (r1_a[17:4] == 14'd0) begin
            case (r1_a)
                A_ID:        rmux = ID_VALUE;
                A_GEN_CFG:   rmux = {62'd0, gen_p};
                A_GEN_SEED:  rmux = {33'd0, gen_seed};
                A_GEN_STATE: rmux = {33'd0, state};
                A_WALK_N:    rmux = {32'd0, walk_n};
                A_GEN_WORDS: rmux = {32'd0, gen_words};
                A_STATUS:    rmux = {59'd0, aborted, lock, wr_ignored, done, busy};
                A_CHK_CFG:   rmux = {62'd0, chk_p};
                A_ERR_CNT:   rmux = {32'd0, err_cnt};
                A_CHK_WORDS: rmux = {32'd0, chk_words};
                A_CAP_COUNT: rmux = {54'd0, cap_count};
                default:     rmux = 64'd0;   // CMD, ABORT, 0x00D .. 0x00F
            endcase
        end else if (r1_a[17:6] == PAGE_INJ_K) begin
            rmux = {31'd0, inj_k[r1_a[5:0]]};
        end else if (r1_a[17:6] == PAGE_INJ_MASK) begin
            rmux = inj_mask[r1_a[5:0]];
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            r1_v       <= 1'b0;
            r2_v       <= 1'b0;
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            r1_v       <= reg_read;
            r2_v       <= r1_v;
            reg_rvalid <= r2_v;
            case (r2_src)
                2'd1:    reg_rdata <= r2_gate ? cap_q  : 64'd0;
                2'd2:    reg_rdata <= r2_gate ? capx_q : 64'd0;
                default: reg_rdata <= r2_val;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        r1_a    <= reg_addr;
        r2_val  <= rmux;
        r2_src  <= (r1_a[17:9] == PAGE_CAP) ? 2'd1 : (r1_a[17:9] == PAGE_CAPX) ? 2'd2 : 2'd0;
        r2_gate <= {1'b0, r1_a[8:0]} < cap_count;
    end
endmodule
