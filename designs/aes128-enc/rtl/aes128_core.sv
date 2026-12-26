// aes128_core: iterative AES-128 forward cipher (FIPS-197), one round per clock, round keys expanded on the fly.
//
// Byte order: a 128-bit value holds byte 0 at [127:120] ... byte 15 at [7:0] (FIPS-197's input order, big-endian).
// State byte 4c + r is row r of column c, so column c is the word [127-32c -: 32] = {row0, row1, row2, row3}.
//
// Timing (edge numbers as spec/architecture.md R-1 counts them):
//   edge t      : start = 1 -> st <= pt ^ key (round 0), kw <= key (rk0), rnd <= 1, busy <= 1
//   edge t+r    : (r = 1..10) round r: st <= Round(st, rk_r), kw <= rk_r, rnd <= r + 1
//   edge t+10   : fin = 1 (rnd == 10): y is the ciphertext (the caller registers it); busy <= 0
// start is taken only while busy = 0 (the caller gates it). Reset (rst_n low, synchronous) clears every register.
module aes128_core (
    input  logic         clk,
    input  logic         rst_n,
    input  logic         start,
    input  logic [127:0] key,
    input  logic [127:0] pt,
    output logic         busy,
    output logic         fin,     // this cycle computes round 10: y is the ciphertext
    output logic [127:0] y        // the state after round rnd
);
    logic [127:0] st;             // the state after round rnd - 1
    logic [127:0] kw;             // the round key rk[rnd - 1]
    logic [3:0]   rnd;            // the round computed this cycle (1..10 while busy)

    // ------------------------------------------------------------------ key step: rk[rnd] from rk[rnd - 1]
    function automatic logic [7:0] rcon(input logic [3:0] n);
        case (n)
            4'd1:    rcon = 8'h01;
            4'd2:    rcon = 8'h02;
            4'd3:    rcon = 8'h04;
            4'd4:    rcon = 8'h08;
            4'd5:    rcon = 8'h10;
            4'd6:    rcon = 8'h20;
            4'd7:    rcon = 8'h40;
            4'd8:    rcon = 8'h80;
            4'd9:    rcon = 8'h1b;
            4'd10:   rcon = 8'h36;
            default: rcon = 8'h00;
        endcase
    endfunction

    wire  [31:0] w0 = kw[127:96];
    wire  [31:0] w1 = kw[95:64];
    wire  [31:0] w2 = kw[63:32];
    wire  [31:0] w3 = kw[31:0];
    wire  [31:0] rotw = {w3[23:0], w3[31:24]};    // RotWord([a0 a1 a2 a3]) = [a1 a2 a3 a0], a0 = [31:24]
    wire  [31:0] subw;
    genvar gk;
    generate
        for (gk = 0; gk < 4; gk = gk + 1) begin : g_ksbox
            aes128_sbox u_s (.x(rotw[8 * gk +: 8]), .y(subw[8 * gk +: 8]));
        end
    endgenerate
    wire  [31:0] tmp = subw ^ {rcon(rnd), 24'h000000};
    wire  [31:0] n0  = w0 ^ tmp;
    wire  [31:0] n1  = w1 ^ w0 ^ tmp;
    wire  [31:0] n2  = w2 ^ w1 ^ w0 ^ tmp;
    wire  [31:0] n3  = w3 ^ w2 ^ w1 ^ w0 ^ tmp;
    wire  [127:0] rk = {n0, n1, n2, n3};

    // ------------------------------------------------------------------ round: ShiftRows, SubBytes, MixColumns, AddRoundKey
    function automatic logic [7:0] xt(input logic [7:0] a);    // {02} * a in GF(2^8), m(x) = 0x11b
        xt = {a[6:0], 1'b0} ^ (a[7] ? 8'h1b : 8'h00);
    endfunction

    function automatic logic [31:0] mix_col(input logic [31:0] c);
        logic [7:0] a0, a1, a2, a3;
        {a0, a1, a2, a3} = c;
        mix_col = {xt(a0) ^ xt(a1) ^ a1 ^ a2 ^ a3,
                   a0 ^ xt(a1) ^ xt(a2) ^ a2 ^ a3,
                   a0 ^ a1 ^ xt(a2) ^ xt(a3) ^ a3,
                   xt(a0) ^ a0 ^ a1 ^ a2 ^ xt(a3)};
    endfunction

    logic [127:0] sh, sb, mx;
    wire          last = (rnd == 4'd10);
    genvar gc, gr, gb;
    generate
        // ShiftRows: s'[r][c] = s[r][(c + r) mod 4]
        for (gc = 0; gc < 4; gc = gc + 1) begin : g_shc
            for (gr = 0; gr < 4; gr = gr + 1) begin : g_shr
                assign sh[127 - 8 * (4 * gc + gr) -: 8] = st[127 - 8 * (4 * ((gc + gr) % 4) + gr) -: 8];
            end
        end
        for (gb = 0; gb < 16; gb = gb + 1) begin : g_sbox
            aes128_sbox u_s (.x(sh[8 * gb +: 8]), .y(sb[8 * gb +: 8]));
        end
        for (gc = 0; gc < 4; gc = gc + 1) begin : g_mix
            assign mx[127 - 32 * gc -: 32] = mix_col(sb[127 - 32 * gc -: 32]);
        end
    endgenerate
    assign y   = (last ? sb : mx) ^ rk;
    assign fin = busy && last;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            busy <= 1'b0;
            rnd  <= 4'd0;
            st   <= '0;
            kw   <= '0;
        end else if (start) begin
            busy <= 1'b1;
            rnd  <= 4'd1;
            st   <= pt ^ key;
            kw   <= key;
        end else if (busy) begin
            st   <= y;
            kw   <= rk;
            if (last) begin
                busy <= 1'b0;
                rnd  <= 4'd0;
            end else begin
                rnd  <= rnd + 4'd1;
            end
        end
    end
endmodule
