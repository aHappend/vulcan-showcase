`timescale 1ns/1ps
// vulcan_sort_network: a pipelined sorting network. One beat of N keys (each with a payload and a keep bit) per clock;
// each beat comes out sorted, one beat per clock, in order.
//
// Contract: the valid lanes (s_keep = 1) come out first, ordered by key
// (DESCENDING = 0: smallest first; 1: largest first), then the invalid lanes as zeros (m_key 0, m_pay 0, m_keep 0);
// m_keep is a prefix of ones (the count of valid lanes). Key orders (KEY_ORDER): 0 unsigned; 1 two's complement;
// 2 IEEE 754-2019 totalOrder over a binary interchange format of KEY_W bits (binary16, bfloat16, binary32, binary64):
// -NaN < -inf < ... < -0 < +0 < ... < +inf < +NaN, NaN payloads ordered by their bits. Equal keys: STABLE = 1 keeps
// input lane order (a stable sort; the lane number is the last compare field); STABLE = 0 leaves them as Batcher's
// odd-even merge network does (strict exchanges, no lane field: log2(N) fewer bits per element).
// Lane i of a beat: s_key[KEY_W*i +: KEY_W], s_pay[PW*i +: PW] (PW = max(PAY_W, 1); PAY_W = 0: keys only, the payload
// ports are 1 bit per lane, unused and driven 0), s_keep[i]; s_last rides along to m_last.
//
// Structure: the key is mapped to an order key once at the input (okey: unsigned compare order; ascending sorts flip it
// so the network always moves the larger compare word to the lower lane), each element is {valid, okey, [~lane],
// [payload]} and the network compares the top 1 + KEY_W [+ log2 N] bits as one unsigned word. Network: Batcher's
// odd-even merge sort (log2N(log2N+1)/2 stages, N=8: 6 stages 19 comparators, 16: 10 / 63, 32: 15 / 191,
// 64: 21 / 543), one register per stage. Pipeline: input register | NS network stages | output buffer
// (2 entries); latency NS + 2 clocks. Flow control: the stages advance together with a registered enable (en = the
// output buffer had a free entry after the previous clock; one copy per stage for fanout); s_ready = en: no
// combinational path from m_ready to s_ready. Steady state one beat per clock.
// Reset: synchronous, active high; drops every beat in flight; s_ready and m_valid are low in every cycle rst is high.
// Datapath registers have no reset.

module vulcan_sort_network #(
    parameter int N          = 16,
    parameter int KEY_W      = 32,
    parameter int PAY_W      = 32,
    parameter int KEY_ORDER  = 0,
    parameter int DESCENDING = 0,
    parameter int STABLE     = 1
) (
    input  logic                                  clk,
    input  logic                                  rst,
    input  logic                                  s_valid,
    output logic                                  s_ready,
    input  logic [N*KEY_W-1:0]                    s_key,
    input  logic [N*((PAY_W > 0) ? PAY_W : 1)-1:0] s_pay,
    input  logic [N-1:0]                          s_keep,
    input  logic                                  s_last,
    output logic                                  m_valid,
    input  logic                                  m_ready,
    output logic [N*KEY_W-1:0]                    m_key,
    output logic [N*((PAY_W > 0) ? PAY_W : 1)-1:0] m_pay,
    output logic [N-1:0]                          m_keep,
    output logic                                  m_last
);
    localparam int PW = (PAY_W > 0) ? PAY_W : 1;
    localparam int LG = $clog2(N);
    localparam int NS = LG * (LG + 1) / 2;                 // network stages
    localparam int LW = (STABLE != 0) ? LG : 0;            // lane field width
    localparam int CW = 1 + KEY_W + LW;                    // compare word {valid, okey, ~lane}
    localparam int EW = CW + PAY_W;                        // element {compare word, payload}
    localparam logic [KEY_W-1:0] MSB = {1'b1, {(KEY_W-1){1'b0}}};
    localparam int LO = CW / 2;

    // Static parameter check: an illegal configuration instantiates an undefined module.
    generate
        if (N < 2 || N > 128 || (N & (N - 1)) != 0 || KEY_W < 2 || KEY_W > 64 || PAY_W < 0 || PAY_W > 64 ||
            KEY_ORDER < 0 || KEY_ORDER > 2 || DESCENDING < 0 || DESCENDING > 1 || STABLE < 0 || STABLE > 1)
        begin : g_bad_parameters
            vulcan_sort_network_illegal_parameters u_illegal();
        end
    endgenerate

    // The order key: an unsigned word whose order is the key order (descending network order).
    function automatic logic [KEY_W-1:0] okey(input logic [KEY_W-1:0] k);
        logic [KEY_W-1:0] t;
        if (KEY_ORDER == 1)      t = k ^ MSB;                      // two's complement: flip the sign bit
        else if (KEY_ORDER == 2) t = k[KEY_W-1] ? ~k : (k ^ MSB);  // totalOrder: negatives reversed below positives
        else                     t = k;
        return (DESCENDING != 0) ? t : ~t;
    endfunction

    function automatic logic [KEY_W-1:0] key_of(input logic [KEY_W-1:0] o);
        logic [KEY_W-1:0] t, k;
        t = (DESCENDING != 0) ? o : ~o;
        if (KEY_ORDER == 1)      k = t ^ MSB;
        else if (KEY_ORDER == 2) k = t[KEY_W-1] ? (t ^ MSB) : ~t;
        else                     k = t;
        return k;
    endfunction

    // a > b on compare words; words over 64 bits as two halves in parallel (shorter carry chains)
    function automatic logic better(input logic [CW-1:0] a, input logic [CW-1:0] b);
        if (CW > 64) return (a[CW-1:LO] > b[CW-1:LO]) || ((a[CW-1:LO] == b[CW-1:LO]) && (a[LO-1:0] > b[LO-1:0]));
        else         return a > b;
    endfunction

    // Batcher's odd-even merge sort, stage s: comparators (x, x + k) for the lanes x where oem_low(x, p, k, N) = 1;
    // stages in order p = 1, 2, 4, .. and, for each p, k = p, p/2, .., 1.
    function automatic integer oem_p(input integer s);
        integer a, b, i, r;
        begin
            i = 0; r = 1;
            for (a = 0; a < 8; a = a + 1)
                for (b = a; b >= 0; b = b - 1) begin
                    if (i == s) r = 1 << a;
                    i = i + 1;
                end
            oem_p = r;
        end
    endfunction

    function automatic integer oem_k(input integer s);
        integer a, b, i, r;
        begin
            i = 0; r = 1;
            for (a = 0; a < 8; a = a + 1)
                for (b = a; b >= 0; b = b - 1) begin
                    if (i == s) r = 1 << b;
                    i = i + 1;
                end
            oem_k = r;
        end
    endfunction

    function automatic integer oem_low(input integer x, input integer p, input integer k, input integer n);
        begin
            if (x + k >= n)  oem_low = 0;
            else if (k == p) oem_low = ((x % (2 * p)) < p) ? 1 : 0;
            else             oem_low = ((((x / k) % 2) == 1) && ((x / (2 * p)) == ((x + k) / (2 * p)))) ? 1 : 0;
        end
    endfunction

    // ---------------------------------------------------------------- flow control: registered, replicated enable
    logic [1:0] occ;                                       // output buffer entries in use
    (* dont_merge *) logic [NS:0] en_q;                    // en_q[0]: input stage, en_q[s+1]: network stage s
    wire  en = en_q[0];
    assign s_ready = en & ~rst;

    // ---------------------------------------------------------------- input stage: encode
    logic [N*EW-1:0] in_q;
    logic            in_v, in_last;
    always_ff @(posedge clk) begin
        if (rst) in_v <= 1'b0;
        else if (en) in_v <= s_valid;
        if (en) in_last <= s_last;
    end
    genvar x, s;
    generate
        for (x = 0; x < N; x = x + 1) begin : g_in
            wire [EW-1:0] e;
            if (STABLE != 0 && PAY_W > 0) begin : g_lp
                localparam integer NLANE = (1 << LG) - 1 - x;     // lower lane first among equal keys
                assign e = s_keep[x] ? {1'b1, okey(s_key[KEY_W*x +: KEY_W]), NLANE[LG-1:0], s_pay[PW*x +: PAY_W]} : '0;
            end else if (STABLE != 0) begin : g_l
                localparam integer NLANE = (1 << LG) - 1 - x;
                assign e = s_keep[x] ? {1'b1, okey(s_key[KEY_W*x +: KEY_W]), NLANE[LG-1:0]} : '0;
            end else if (PAY_W > 0) begin : g_p
                assign e = s_keep[x] ? {1'b1, okey(s_key[KEY_W*x +: KEY_W]), s_pay[PW*x +: PAY_W]} : '0;
            end else begin : g_k
                assign e = s_keep[x] ? {1'b1, okey(s_key[KEY_W*x +: KEY_W])} : '0;
            end
            always_ff @(posedge clk) if (en) in_q[EW*x +: EW] <= e;
        end
    endgenerate

    // ---------------------------------------------------------------- network stages
    wire [N*EW-1:0] stg  [NS+1];
    wire            stgv [NS+1];
    wire            stgl [NS+1];
    assign stg[0] = in_q;
    assign stgv[0] = in_v;
    assign stgl[0] = in_last;
    generate
        for (s = 0; s < NS; s = s + 1) begin : g_st
            localparam integer P = oem_p(s);
            localparam integer KD = oem_k(s);
            wire [N-1:0]    sw;                            // sw[x]: comparator (x, x + KD) exchanges
            wire [N*EW-1:0] d;
            logic [N*EW-1:0] q;
            logic           qv, ql;
            for (x = 0; x < N; x = x + 1) begin : g_x
                if (oem_low(x, P, KD, N) != 0) begin : g_lo
                    assign sw[x] = better(stg[s][EW*(x+KD) + EW-1 -: CW], stg[s][EW*x + EW-1 -: CW]);
                    assign d[EW*x +: EW] = sw[x] ? stg[s][EW*(x+KD) +: EW] : stg[s][EW*x +: EW];
                end else if (x >= KD && oem_low(x - KD, P, KD, N) != 0) begin : g_hi
                    assign sw[x] = 1'b0;
                    assign d[EW*x +: EW] = sw[x-KD] ? stg[s][EW*(x-KD) +: EW] : stg[s][EW*x +: EW];
                end else begin : g_pass
                    assign sw[x] = 1'b0;
                    assign d[EW*x +: EW] = stg[s][EW*x +: EW];
                end
            end
            always_ff @(posedge clk) begin
                if (rst) qv <= 1'b0;
                else if (en_q[s+1]) qv <= stgv[s];
                if (en_q[s+1]) begin
                    q  <= d;
                    ql <= stgl[s];
                end
            end
            assign stg[s+1] = q;
            assign stgv[s+1] = qv;
            assign stgl[s+1] = ql;
        end
    endgenerate

    // ---------------------------------------------------------------- decode and output buffer (2 entries)
    wire [N*KEY_W-1:0] dk;
    wire [N*PW-1:0]    dp;
    wire [N-1:0]       dv;
    generate
        for (x = 0; x < N; x = x + 1) begin : g_out
            wire [EW-1:0] e = stg[NS][EW*x +: EW];
            assign dv[x] = e[EW-1];
            assign dk[KEY_W*x +: KEY_W] = e[EW-1] ? key_of(e[EW-2 -: KEY_W]) : '0;
            if (PAY_W > 0) begin : g_p
                assign dp[PW*x +: PW] = e[EW-1] ? e[PAY_W-1:0] : '0;
            end else begin : g_np
                assign dp[PW*x +: PW] = 1'b0;
                wire unused_pay = s_pay[x];               // PAY_W = 0: the 1-bit payload ports are not used
            end
        end
    endgenerate

    logic [N*KEY_W-1:0] o_key, k_key;
    logic [N*PW-1:0]    o_pay, k_pay;
    logic [N-1:0]       o_keep, k_keep;
    logic               o_last, k_last;
    wire arrive = en & stgv[NS];                           // the last stage hands a beat to the buffer
    wire pop    = (occ != 2'd0) & m_ready;
    wire [1:0] occ_n = occ + {1'b0, arrive} - {1'b0, pop};
    always_ff @(posedge clk) begin
        if (rst) begin
            occ <= 2'd0;
        end else begin
            occ <= occ_n;
        end
        // entry O (the output) takes the arriving beat when it is (or becomes) the oldest, else the skid entry K
        if ((occ == 2'd0 && arrive) || (occ == 2'd1 && arrive && pop)) begin
            o_key <= dk; o_pay <= dp; o_keep <= dv; o_last <= stgl[NS];
        end else if (occ == 2'd2 && pop) begin
            o_key <= k_key; o_pay <= k_pay; o_keep <= k_keep; o_last <= k_last;
        end
        if ((occ == 2'd1 && arrive && !pop) || (occ == 2'd2 && arrive && pop)) begin
            k_key <= dk; k_pay <= dp; k_keep <= dv; k_last <= stgl[NS];
        end
    end
    always_ff @(posedge clk) en_q <= {(NS+1){~rst & (occ_n != 2'd2)}};

    assign m_valid = (occ != 2'd0) & ~rst;
    assign m_key   = o_key;
    assign m_pay   = o_pay;
    assign m_keep  = o_keep;
    assign m_last  = o_last;
endmodule
