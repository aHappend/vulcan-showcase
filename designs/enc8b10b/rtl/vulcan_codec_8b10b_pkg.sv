// vulcan_codec_8b10b_pkg: the 8b/10b code (IEEE 802.3 clause 36, tables 36-1 and 36-2), shared by
// vulcan_codec_8b10b_enc and vulcan_codec_8b10b_dec. A byte HGF EDCBA (A bit 0) is the 5b/6b sub-block of EDCBA then
// the 3b/4b of HGF; the code group's bits a b c d e i f g h j go to bits 0 .. 9 (a, the first on the line, bit 0). RD 1
// is positive.
`timescale 1ns/1ps
package vulcan_codec_8b10b_pkg;
    // the RD- column of the 5b/6b table, abcdei with a the leftmost bit
    function automatic logic [5:0] t6(input logic [4:0] x);
        case (x)
            5'd0:  t6 = 6'b100111;  5'd1:  t6 = 6'b011101;  5'd2:  t6 = 6'b101101;  5'd3:  t6 = 6'b110001;
            5'd4:  t6 = 6'b110101;  5'd5:  t6 = 6'b101001;  5'd6:  t6 = 6'b011001;  5'd7:  t6 = 6'b111000;
            5'd8:  t6 = 6'b111001;  5'd9:  t6 = 6'b100101;  5'd10: t6 = 6'b010101;  5'd11: t6 = 6'b110100;
            5'd12: t6 = 6'b001101;  5'd13: t6 = 6'b101100;  5'd14: t6 = 6'b011100;  5'd15: t6 = 6'b010111;
            5'd16: t6 = 6'b011011;  5'd17: t6 = 6'b100011;  5'd18: t6 = 6'b010011;  5'd19: t6 = 6'b110010;
            5'd20: t6 = 6'b001011;  5'd21: t6 = 6'b101010;  5'd22: t6 = 6'b011010;  5'd23: t6 = 6'b111010;
            5'd24: t6 = 6'b110011;  5'd25: t6 = 6'b100110;  5'd26: t6 = 6'b010110;  5'd27: t6 = 6'b110110;
            5'd28: t6 = 6'b001110;  5'd29: t6 = 6'b101110;  5'd30: t6 = 6'b011110;  default: t6 = 6'b101011;
        endcase
    endfunction

    // the RD- column of the 3b/4b table, fghj with f the leftmost bit; 7 the primary (P7)
    function automatic logic [3:0] t4(input logic [2:0] y);
        case (y)
            3'd0: t4 = 4'b1011;  3'd1: t4 = 4'b1001;  3'd2: t4 = 4'b0101;  3'd3: t4 = 4'b1100;
            3'd4: t4 = 4'b1101;  3'd5: t4 = 4'b1010;  3'd6: t4 = 4'b0110;  default: t4 = 4'b1110;
        endcase
    endfunction

    localparam logic [3:0] A7 = 4'b0111;  // the alternate D.x.7 / K.x.7, RD- column

    function automatic int ones6(input logic [5:0] s);
        ones6 = 0;
        for (int i = 0; i < 6; i++) ones6 += int'(s[i]);
    endfunction

    function automatic int ones4(input logic [3:0] s);
        ones4 = 0;
        for (int i = 0; i < 4; i++) ones4 += int'(s[i]);
    endfunction

    function automatic logic k_valid(input logic [7:0] d);
        k_valid = d[4:0] == 5'd28 || (d[7:5] == 3'd7 &&
                  (d[4:0] == 5'd23 || d[4:0] == 5'd27 || d[4:0] == 5'd29 || d[4:0] == 5'd30));
    endfunction

    // the code group of d (k: a control group, one of the twelve) at running disparity rd; returns {rd after, code}
    function automatic logic [10:0] encode(input logic [7:0] d, input logic k, input logic rd);
        logic [4:0] x;
        logic [2:0] y;
        logic [5:0] s6;
        logic [3:0] s4;
        logic       u6, u4, rd4, a7;
        x = d[4:0];
        y = d[7:5];
        s6 = (k && x == 5'd28) ? 6'b001111 : t6(x);
        u6 = ones6(s6) != 3;
        u4 = y == 3'd0 || y == 3'd4 || y == 3'd7;
        rd4 = rd ^ u6;
        a7 = y == 3'd7 && (k || (!rd4 && (x == 5'd17 || x == 5'd18 || x == 5'd20)) ||
                                (rd4 && (x == 5'd11 || x == 5'd13 || x == 5'd14)));
        s4 = a7 ? A7 : t4(y);
        if (k) begin
            // RD-: the 4b of the RD+ column (after an unbalanced 6b); RD+: the complement of the RD- group
            if (u4 || y == 3'd3) s4 = ~s4;
            if (rd) begin
                s6 = ~s6;
                s4 = ~s4;
            end
        end else begin
            if (rd && (u6 || s6 == 6'b111000)) s6 = ~s6;
            if (rd4 && (u4 || y == 3'd3)) s4 = ~s4;
        end
        encode = {rd ^ u6 ^ u4, s4[0], s4[1], s4[2], s4[3], s6[0], s6[1], s6[2], s6[3], s6[4], s6[5]};
    endfunction

    // a code group's byte, control flag and validity at running disparity rd; known 0: rd not yet known (no disparity
    // error). Returns {cerr, derr, known after, rd after, k, d}: cerr the group is in neither column (d, k then 0),
    // derr it is only in the other column; rd after by clause 36's rules on the received sub-blocks.
    function automatic logic [12:0] decode(input logic [9:0] c, input logic rd, input logic known);
        logic [5:0] s6;
        logic [3:0] s4, q4;
        logic [4:0] x;
        logic [2:0] y;
        logic       k28, kk, vm, vp, cerr, derr, r6, r4, kn;
        logic [7:0] d;
        /* verilator lint_off UNUSEDSIGNAL */  // the disparity after: the group's own rules give it
        logic [10:0] e0, e1;
        /* verilator lint_on UNUSEDSIGNAL */
        int         n6, n4;
        s6 = {c[0], c[1], c[2], c[3], c[4], c[5]};
        s4 = {c[6], c[7], c[8], c[9]};
        k28 = s6 == 6'b001111 || s6 == 6'b110000;
        x = 5'd28;
        if (!k28)
            for (int v = 0; v < 32; v++)
                if (s6 == t6(5'(v)) || ((ones6(t6(5'(v))) != 3 || v == 7) && s6 == ~t6(5'(v)))) x = 5'(v);
        q4 = (k28 && s6 == 6'b110000) ? ~s4 : s4;
        y = 3'd7;
        for (int v = 0; v < 7; v++)
            if (q4 == t4(3'(v)) || ((v == 0 || v == 3 || v == 4) && q4 == ~t4(3'(v)))) y = 3'(v);
        kk = k28 || ((q4 == A7 || q4 == ~A7) && (x == 5'd23 || x == 5'd27 || x == 5'd29 || x == 5'd30));
        d = {y, x};
        e0 = encode(d, kk, 1'b0);
        e1 = encode(d, kk, 1'b1);
        vm = e0[9:0] == c;
        vp = e1[9:0] == c;
        cerr = !(vm || vp);
        derr = !cerr && known && !(rd ? vp : vm);
        n6 = ones6(s6);
        n4 = ones4(s4);
        r6 = (n6 > 3 || s6 == 6'b000111) ? 1'b1 : (n6 < 3 || s6 == 6'b111000) ? 1'b0 : rd;
        r4 = (n4 > 2 || s4 == 4'b0011) ? 1'b1 : (n4 < 2 || s4 == 4'b1100) ? 1'b0 : r6;
        kn = known || n6 != 3 || s6 == 6'b000111 || s6 == 6'b111000 || n4 != 2 || s4 == 4'b0011 || s4 == 4'b1100;
        decode = {cerr, derr, kn, r4, kk && !cerr, cerr ? 8'd0 : d};
    endfunction
endpackage
