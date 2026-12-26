`timescale 1ns/1ps
// irq_plic: a modified copy of the IP library's vulcan_rv_plic (ip:vulcan/ip/rv_plic/rtl/vulcan_rv_plic.sv, sha256
// d4f6ff87d91c97dbc983db164899d966518b7d83ffd7c74d43b838ab16b2f7ee), for order 20261225-1f05fa (irq_ctrl).
// Changes against the library file, nothing else:
//   1. the module is renamed irq_plic;
//   2. the claim selects among the sources pending and enabled for the context, NOT gated by the threshold (PLIC
//      1.0.0: "the claim operation is not affected by the setting of the priority threshold register"; spec A-16).
//      A new per-context register cand_r <= pend & en (same timing as the library's elig_r, so the claim still
//      evaluates S(a)) feeds the claim tree; a priority-0 source never wins (slot 0 wins ties, ID 0 = no claim).
//      eip keeps elig_r = pend & en & (priority > threshold) with its library timing (spec A-18).
// The library's description below is kept; where it says the claim needs priority > threshold, read change 2.
//
// vulcan_rv_plic: RISC-V platform-level interrupt controller (RISC-V PLIC specification 1.0.0 register map), level-
// triggered gateways, on the mmio_word slave port (64 MiB window).
//
//   0x000000 + 4i                priority[i]   PRIO_BITS RW (WARL: upper bits read 0); source 0 reserved (reads 0)
//   0x001000 + 4(i/32)           pending       read-only, bit i%32 = source i
//   0x002000 + 0x80*c + 4(i/32)  enable[c]     RW, bit i%32 = source i (bit of source 0 and absent sources read 0)
//   0x200000 + 0x1000*c          threshold[c]  PRIO_BITS RW (WARL)
//   0x200004 + 0x1000*c          claim[c] (read) / complete[c] (write)
//   other offsets read 0 and ignore writes; rsp_error is always 0. 32-bit registers on a 64-bit port: an access
//   covers the registers whose bytes lie inside [addr, addr + 2^size); writes take the bytes req_wstrb names.
//
// Gateways (level-triggered): source i becomes pending while its line is high and it is neither pending nor in
// service. A claim of context c returns the ID of the highest-priority source that is pending, enabled for c and has
// priority > threshold[c] (equal priorities: the lowest ID), clears its pending bit and puts it in service; it
// returns 0 and changes nothing when there is none. A completion (a write of an ID to complete[c]) ends the service
// of that source when the ID is a source enabled for c, else it is ignored (spec 1.0.0). eip[c] = some source pending,
// enabled for c, with priority > threshold[c].
//
// Timing contract (cycle a = the cycle a request is accepted; S(t) = the state in cycle t):
//   - every access is evaluated against S(a): reads return S(a) (the pending bits of cycle a), a claim selects
//     among the sources eligible in S(a); its writes, claim and completion change the state at the end of cycle
//     a + 5 (S(a + 6)); the response is valid from cycle a + 6 (held until rsp_ready); req_ready is high again the
//     cycle after the response handshake (one request in flight: every access sees all earlier ones).
//   - irq_src(t) is registered (cycle t + 1); a source becomes pending in S(t + 2); eip(t) = OR over the sources
//     eligible in S(t - 2). So a line raised in cycle t is seen by a claim accepted in cycle >= t + 2, and eip follows
//     it from cycle t + 4; a register write or claim accepted in cycle a shows on eip from cycle a + 8 (a
//     completion ends the service in S(a + 6), a line still high pends again in S(a + 7), on eip from a + 9).
// irq_src: levels synchronous to clk (an asynchronous source needs a synchronizer in the glue).
// clk = comp_clk, rst = comp_reset (synchronous, active high): all state returns to 0 (priorities, enables,
// thresholds, pending, in service, eip), an access in flight is dropped (no response), req_ready and rsp_valid are
// low while rst is high.
module irq_plic #(
    parameter int SOURCES = 31,    // interrupt sources 1 .. SOURCES (1 .. 63)
    parameter int CONTEXTS = 2,    // contexts (1 .. 8: e.g. M and S of each hart)
    parameter int PRIO_BITS = 3,   // priority / threshold width (1 .. 7)
    parameter int AW = 26          // byte offset width of the 64 MiB window (fixed: 26)
) (
    input  wire                clk,
    input  wire                rst,
    input  wire                req_valid,
    output wire                req_ready,
    input  wire                req_write,
    input  wire [AW-1:0]       req_addr,
    input  wire [63:0]         req_wdata,
    input  wire [7:0]          req_wstrb,
    input  wire [1:0]          req_size,
    output wire                rsp_valid,
    input  wire                rsp_ready,
    output wire [63:0]         rsp_rdata,
    output wire                rsp_error,
    input  wire [SOURCES:1]    irq_src,
    output wire [CONTEXTS-1:0] eip
);
    // Static checks: an illegal parameter stops elaboration (the module below does not exist).
    generate
        if (SOURCES < 1 || SOURCES > 63 || CONTEXTS < 1 || CONTEXTS > 8 || PRIO_BITS < 1 || PRIO_BITS > 7 || AW != 26)
        begin : g_illegal_parameters
            irq_plic_illegal_parameters u_illegal ();
        end
    endgenerate

    localparam int PB = PRIO_BITS;
    localparam int CW = PB + 6;              // claim candidate {priority, id}

    genvar i, c, j, k;

    // ---------------------------------------------------------------- request / response handshake
    reg        busy_q;                       // a request is accepted and its response not yet taken
    reg        v1, v2, v3, v4, v5;           // the accepted request in stage X1 .. X4, EX
    reg        rsp_q;
    reg        op_write;                     // the request; held from acceptance until the next one
    reg [25:0] op_addr;
    // write data and strobes: which bits a write can reach depends on SOURCES / PRIO_BITS
    /* verilator lint_off UNUSEDSIGNAL */
    reg [63:0] op_wdata;
    /* verilator lint_on UNUSEDSIGNAL */
    reg [7:0]  op_wstrb;
    reg [1:0]  op_size;
    reg [63:0] snap_pend;                    // the pending bits of the acceptance cycle
    reg [63:0] rdata_q;

    assign req_ready = ~busy_q & ~rst;
    assign rsp_valid = rsp_q & ~rst;
    assign rsp_rdata = rdata_q;
    assign rsp_error = 1'b0;
    wire accept = req_valid & req_ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            busy_q <= 1'b0;
            {v1, v2, v3, v4, v5} <= 5'd0;
            rsp_q <= 1'b0;
        end else begin
            {v1, v2, v3, v4, v5} <= {accept, v1, v2, v3, v4};
            if (accept) busy_q <= 1'b1;
            else if (rsp_q && rsp_ready) busy_q <= 1'b0;
            if (v5) rsp_q <= 1'b1;
            else if (rsp_ready) rsp_q <= 1'b0;
        end
    end

    // ---------------------------------------------------------------- state (registers live in g_src / g_ctx)
    wire [SOURCES:1]   pend_w;               // pending
    wire [PB-1:0]      prio_w [1:SOURCES];
    wire [SOURCES:1]   en_w   [CONTEXTS];
    wire [SOURCES:1]   cand_w [CONTEXTS]; // claim candidates: pending, enabled (of the previous cycle; no threshold)
    wire [PB-1:0]      thr_w  [CONTEXTS];
    wire [CONTEXTS-1:0] eip_w;

    // padded views: 64 source slots (slot 0 and slots above SOURCES are 0), 8 context slots
    wire [63:0]      pend64 = 64'({pend_w, 1'b0});
    wire [PB-1:0]    prio_pad [64];
    wire [63:0]      en_pad   [8];
    wire [63:0]      cand_pad [8];
    wire [PB-1:0]    thr_pad  [8];
    generate
        for (i = 0; i < 64; i = i + 1) begin : g_prio_pad
            if (i >= 1 && i <= SOURCES) begin : g_src
                assign prio_pad[i] = prio_w[i];
            end else begin : g_none
                assign prio_pad[i] = '0;
            end
        end
        for (c = 0; c < 8; c = c + 1) begin : g_ctx_pad
            if (c < CONTEXTS) begin : g_ctx
                assign en_pad[c]   = 64'({en_w[c], 1'b0});
                assign cand_pad[c] = 64'({cand_w[c], 1'b0});
                assign thr_pad[c]  = thr_w[c];
            end else begin : g_none
                assign en_pad[c]   = 64'd0;
                assign cand_pad[c] = 64'd0;
                assign thr_pad[c]  = '0;
            end
        end
    endgenerate

    always_ff @(posedge clk) begin
        if (accept) begin
            op_write  <= req_write;
            op_addr   <= req_addr;
            op_wdata  <= req_wdata;
            op_wstrb  <= req_wstrb;
            op_size   <= req_size;
            snap_pend <= pend64;
        end
    end

    // ---------------------------------------------------------------- X1: decode (registered for X2 .. EX)
    wire [22:0] word = op_addr[25:3];        // the naturally aligned 64-bit word
    wire [7:0] lanes_x = (op_size == 2'd3) ? 8'hFF :
                         (op_size == 2'd2) ? (8'h0F << {op_addr[2], 2'b00}) :
                         (op_size == 2'd1) ? (8'h03 << {op_addr[2:1], 1'b0}) :
                                             (8'h01 << op_addr[2:0]);
    // 0x000000 + 8p: priorities 2p, 2p+1; 0x001000: pending; 0x002000 + 0x80*c: enables of c (word pair 0 holds
    // sources 0..63); 0x200000 + 0x1000*c: threshold of c (lanes 0-3) and claim / complete of c (lanes 4-7)
    wire in_ctx_page = (word[22:12] == 11'h040) && ({1'b0, word[11:9]} < 4'(CONTEXTS)) && (word[8:0] == 9'd0);
    reg        d_prio, d_pend, d_en, d_ctx, d_claim, d_comp;
    reg [8:0]  d_pair;                       // priority pair: IDs 2p (lanes 0-3) and 2p+1 (lanes 4-7)
    reg [2:0]  d_c;                          // context of an enable or threshold / claim access
    reg [7:0]  lanes;
    always_ff @(posedge clk) begin
        if (v1) begin
            d_prio  <= (word[22:9] == 14'd0);
            d_pend  <= (word == 23'h000200);
            d_en    <= (word[22:7] == 16'h0008) && ({1'b0, word[6:4]} < 4'(CONTEXTS)) && (word[3:0] == 4'd0);
            d_ctx   <= in_ctx_page;
            d_claim <= in_ctx_page && !op_write && (|lanes_x[7:4]);    // a read covering a byte of claim
            d_comp  <= in_ctx_page && op_write && (|op_wstrb[7:4]);    // a write of a byte of complete
            d_pair  <= word[8:0];
            d_c     <= (word[22:12] == 11'h040) ? word[11:9] : word[6:4];
            lanes   <= lanes_x;
        end
    end

    // ---------------------------------------------------------------- claim selection: X1 leaves, X2 .. X4 tree
    function automatic logic [CW-1:0] pick(input logic [CW-1:0] l, input logic [CW-1:0] r);
        pick = (r[CW-1:6] > l[CW-1:6]) ? r : l;   // equal priorities: the left one (the lower ID)
    endfunction

    wire [2:0]      ctx_raw = word[11:9];    // the claim's context (decoded and checked in d_claim)
    wire [64*CW-1:0] leaf;
    reg  [64*CW-1:0] leaf_q;
    generate
        for (i = 0; i < 64; i = i + 1) begin : g_leaf
            if (i >= 1 && i <= SOURCES) begin : g_real
                assign leaf[CW*i +: CW] = {cand_pad[ctx_raw][i] ? prio_w[i] : {PB{1'b0}}, 6'(i)};
            end else begin : g_none
                assign leaf[CW*i +: CW] = {{PB{1'b0}}, 6'(i)};
            end
        end
    endgenerate
    always_ff @(posedge clk) begin
        if (v1) leaf_q <= leaf;
    end

    // X2: 64 -> 16, X3: 16 -> 4, X4: 4 -> 1 (two tree levels per stage)
    reg [16*CW-1:0] s2_q;
    reg [4*CW-1:0]  s3_q;
    reg [5:0]       claim_q;
    generate
        for (j = 0; j < 16; j = j + 1) begin : g_s2
            always_ff @(posedge clk) begin
                if (v2) s2_q[CW*j +: CW] <= pick(pick(leaf_q[CW*(4*j) +: CW], leaf_q[CW*(4*j+1) +: CW]),
                                                 pick(leaf_q[CW*(4*j+2) +: CW], leaf_q[CW*(4*j+3) +: CW]));
            end
        end
        for (j = 0; j < 4; j = j + 1) begin : g_s3
            always_ff @(posedge clk) begin
                if (v3) s3_q[CW*j +: CW] <= pick(pick(s2_q[CW*(4*j) +: CW], s2_q[CW*(4*j+1) +: CW]),
                                                 pick(s2_q[CW*(4*j+2) +: CW], s2_q[CW*(4*j+3) +: CW]));
            end
        end
    endgenerate
    wire [CW-1:0] root_l = pick(s3_q[0 +: CW], s3_q[CW +: CW]);
    wire [CW-1:0] root_r = pick(s3_q[2*CW +: CW], s3_q[3*CW +: CW]);
    always_ff @(posedge clk) begin           // 0 when no source is eligible (every leaf priority 0: slot 0 wins)
        if (v4) claim_q <= (root_r[CW-1:6] > root_l[CW-1:6]) ? root_r[5:0] : root_l[5:0];
    end

    // ---------------------------------------------------------------- read data: X2 select, X3 lanes
    wire [63:0] lane_bits;
    /* verilator lint_off UNUSEDSIGNAL */
    wire [63:0] strobe_bits;
    /* verilator lint_on UNUSEDSIGNAL */
    generate
        for (k = 0; k < 8; k = k + 1) begin : g_lane
            assign lane_bits[8*k +: 8]   = {8{lanes[k]}};
            assign strobe_bits[8*k +: 8] = {8{op_wstrb[k]}};
        end
    endgenerate
    wire        pair_ok = (d_pair[8:5] == 4'd0);
    wire [PB-1:0] prio_lo = pair_ok ? prio_pad[{d_pair[4:0], 1'b0}] : {PB{1'b0}};
    wire [PB-1:0] prio_hi = pair_ok ? prio_pad[{d_pair[4:0], 1'b1}] : {PB{1'b0}};
    reg  [63:0] rdx_q, rd_q;
    always_ff @(posedge clk) begin
        if (v2) rdx_q <= (d_prio ? {32'(prio_hi), 32'(prio_lo)} : 64'd0)
                       | (d_pend ? snap_pend : 64'd0)
                       | (d_en   ? en_pad[d_c] : 64'd0)
                       | (d_ctx  ? {32'd0, 32'(thr_pad[d_c])} : 64'd0);
        if (v3) rd_q <= op_write ? 64'd0 : (rdx_q & lane_bits);
    end

    // ---------------------------------------------------------------- completion check (X3)
    wire [31:0] comp_word = op_wdata[63:32] & strobe_bits[63:32];
    reg         comp_ok_q;
    reg  [5:0]  comp_id_q;
    always_ff @(posedge clk) begin
        if (v3) begin
            // a source enabled for the context (slot 0 and slots above SOURCES have no enable bit)
            comp_ok_q <= d_comp && (comp_word[31:6] == 26'd0) && en_pad[d_c][comp_word[5:0]];
            comp_id_q <= comp_word[5:0];
        end
    end

    // ---------------------------------------------------------------- EX: writes, claim, completion, response
    wire wr_ex    = v5 & op_write;
    wire claim_go = v5 & d_claim & (claim_q != 6'd0);
    wire comp_go  = v5 & comp_ok_q;

    always_ff @(posedge clk) begin
        if (v5) rdata_q <= rd_q | ((d_claim ? {26'd0, claim_q, 32'd0} : 64'd0) & lane_bits);
    end

    generate
        for (i = 1; i <= SOURCES; i = i + 1) begin : g_src
            localparam logic [8:0] PAIR = 9'(i / 2);
            localparam int   LANE = (i % 2) * 4;
            reg          lvl_r, pend_r, insvc_r;
            reg [PB-1:0] prio_r;
            wire claimed   = claim_go & (claim_q == 6'(i));
            wire completed = comp_go & (comp_id_q == 6'(i));
            wire prio_we   = wr_ex & d_prio & (d_pair == PAIR) & op_wstrb[LANE];
            always_ff @(posedge clk) begin
                if (rst) begin
                    lvl_r   <= 1'b0;
                    pend_r  <= 1'b0;
                    insvc_r <= 1'b0;
                    prio_r  <= '0;
                end else begin
                    lvl_r   <= irq_src[i];
                    pend_r  <= (pend_r & ~claimed) | (lvl_r & ~pend_r & ~insvc_r);
                    insvc_r <= (insvc_r | claimed) & ~completed;
                    if (prio_we) prio_r <= op_wdata[8*LANE +: PB];
                end
            end
            assign pend_w[i] = pend_r;
            assign prio_w[i] = prio_r;
        end
        for (c = 0; c < CONTEXTS; c = c + 1) begin : g_ctx
            reg [SOURCES:1] en_r, elig_r, cand_r;
            reg [PB-1:0]    thr_r;
            reg             eip_r;
            wire en_we  = wr_ex & d_en & (d_c == 3'(c));
            wire thr_we = wr_ex & d_ctx & (d_c == 3'(c)) & op_wstrb[0];
            wire [SOURCES:1] en_new = (op_wdata[SOURCES:1] & strobe_bits[SOURCES:1]) | (en_r & ~strobe_bits[SOURCES:1]);
            wire [SOURCES:1] gt;             // priority > threshold, per source
            for (i = 1; i <= SOURCES; i = i + 1) begin : g_gt
                assign gt[i] = prio_w[i] > thr_r;
            end
            always_ff @(posedge clk) begin
                if (rst) begin
                    en_r   <= '0;
                    thr_r  <= '0;
                    elig_r <= '0;
                    cand_r <= '0;
                    eip_r  <= 1'b0;
                end else begin
                    if (en_we) en_r <= en_new;
                    if (thr_we) thr_r <= op_wdata[PB-1:0];
                    elig_r <= pend_w & en_r & gt;     // eip: above the threshold
                    cand_r <= pend_w & en_r;          // claim: threshold not applied (PLIC 1.0.0)
                    eip_r  <= |elig_r;
                end
            end
            assign en_w[c]   = en_r;
            assign thr_w[c]  = thr_r;
            assign cand_w[c] = cand_r;
            assign eip_w[c]  = eip_r;
        end
    endgenerate

    assign eip = eip_w;
endmodule
