// packbits: PackBits (TIFF) encoder / decoder on the softreg shell of longspeak-a10.
// Register map, bus timing and the start / done / reject rules: spec/architecture.md (§2-§6).
// Micro-architecture: notes/design.md.
module packbits (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h5041_434B_4249_5453;  // "PACKBITS"

    // ---------------- state registers ----------------
    logic        busy, done, err_trunc, err_over, err_len, op_dec;
    logic [63:0] in_len, out_max, op_count;
    logic [12:0] out_len;                 // 0..4128

    // ---------------- write decode (R4: busy before the edge) ----------------
    logic wr, rd;
    logic a_ctrl, a_inlen, a_outmax, a_inbuf;
    assign wr       = reg_write & rst_n;
    assign rd       = reg_read & rst_n;
    assign a_ctrl   = (reg_addr == 18'h00001);
    assign a_inlen  = (reg_addr == 18'h00002);
    assign a_outmax = (reg_addr == 18'h00003);
    assign a_inbuf  = (reg_addr[17:10] == 8'h01);   // 0x00400 .. 0x007FF

    // the limits, on the whole 64-bit values
    logic enc_too_long, dec_too_long, omax_too_big;
    assign enc_too_long = (|in_len[63:13])  | (in_len[12]  & (|in_len[11:0]));   // > 4096
    assign dec_too_long = (|in_len[63:14])  | (in_len[13]  & (|in_len[12:0]));   // > 8192
    assign omax_too_big = (|out_max[63:13]) | (out_max[12] & (|out_max[11:0]));  // > 4096

    logic ctrl_wr, cmd_enc, cmd_dec, reject, accept;
    assign ctrl_wr = wr & a_ctrl & ~busy;
    assign cmd_enc = ctrl_wr & (reg_wdata[1:0] == 2'b01);
    assign cmd_dec = ctrl_wr & (reg_wdata[1:0] == 2'b10);
    assign reject  = (cmd_enc & enc_too_long) | (cmd_dec & (dec_too_long | omax_too_big));
    assign accept  = (cmd_enc | cmd_dec) & ~reject;

    // ---------------- engine ----------------
    logic [9:0]  in_raddr;
    logic [63:0] in_q;
    logic        wr_v;
    logic [12:0] wr_pos;
    logic [7:0]  wr_data;
    logic        eng_fin, eng_trunc, eng_over;
    logic [12:0] eng_len;

    packbits_engine u_engine (
        .clk        (clk),
        .rst_n      (rst_n),
        .start      (accept),
        .start_dec  (cmd_dec),
        .start_len  (in_len[13:0]),
        .start_omax (out_max[12:0]),
        .in_raddr   (in_raddr),
        .in_q       (in_q),
        .wr_v       (wr_v),
        .wr_pos     (wr_pos),
        .wr_data    (wr_data),
        .fin        (eng_fin),
        .res_len    (eng_len),
        .res_trunc  (eng_trunc),
        .res_over   (eng_over)
    );

    // IN_BUF: 1024 x 64, written by the host only (while not busy), read by the engine only
    packbits_sdp #(.W(64), .D(1024), .AW(10)) u_inbuf (
        .clk   (clk),
        .we    (wr & a_inbuf & ~busy),
        .waddr (reg_addr[9:0]),
        .wdata (reg_wdata),
        .raddr (in_raddr),
        .q     (in_q)
    );

    // ---------------- host read pipeline (R1: latency 2) ----------------
    // edge r:   rv1 / ra1 <= the read
    // edge r+1: stage 2 <= register value and OUT_BUF byte mask (state after edge r, R3);
    //           the OUT_BUF lanes sample ra1 (their q is valid after edge r+1)
    // edge r+2: reg_rdata / reg_rvalid
    logic        rv1, rv2;
    logic [17:0] ra1;
    logic        rsel_ram2;
    logic [7:0]  rmask2;
    logic [63:0] rdat2;
    logic [63:0] ob_q;

    // OUT_BUF: eight byte lanes, 1024 x 8 each (words 0..515 used); byte k in lane k mod 8, word k / 8
    logic [7:0] lane_we;
    assign lane_we = wr_v ? (8'b1 << wr_pos[2:0]) : 8'b0;

    genvar gi;
    generate
        for (gi = 0; gi < 8; gi = gi + 1) begin : g_lane
            packbits_sdp #(.W(8), .D(1024), .AW(10)) u_ram (
                .clk   (clk),
                .we    (lane_we[gi]),
                .waddr (wr_pos[12:3]),
                .wdata (wr_data),
                .raddr (ra1[9:0]),
                .q     (ob_q[8*gi +: 8])
            );
        end
    endgenerate

    logic [63:0] status;
    assign status = {55'd0, op_dec, 3'd0, err_len, err_over, err_trunc, done, busy};

    // byte mask of OUT_BUF word w: bytes k = 8w+i < OUT_LEN, none while busy, none for w >= 516
    logic [9:0]  rw;
    logic [9:0]  ol_word;
    logic [7:0]  rmask_c;
    assign rw      = ra1[9:0];
    assign ol_word = out_len[12:3];
    always_comb begin
        if (busy || rw >= 10'd516)  rmask_c = 8'h00;
        else if (rw < ol_word)      rmask_c = 8'hFF;
        else if (rw == ol_word)     rmask_c = 8'((9'd1 << out_len[2:0]) - 9'd1);
        else                        rmask_c = 8'h00;
    end

    logic [63:0] rdat_c;
    always_comb begin
        if (ra1[17:3] != 15'd0) rdat_c = 64'd0;
        else begin
            case (ra1[2:0])
                3'd0:    rdat_c = ID_VALUE;
                3'd2:    rdat_c = in_len;
                3'd3:    rdat_c = out_max;
                3'd4:    rdat_c = status;
                3'd5:    rdat_c = {51'd0, out_len};
                3'd6:    rdat_c = op_count;
                default: rdat_c = 64'd0;           // CTRL (1) and 7 read 0
            endcase
        end
    end

    logic [63:0] bmask2;
    always_comb begin
        for (int i = 0; i < 8; i++) bmask2[8*i +: 8] = {8{rmask2[i]}};
    end

    always_ff @(posedge clk) begin
        ra1 <= reg_addr;
        if (!rst_n) begin
            rv1        <= 1'b0;
            rv2        <= 1'b0;
            reg_rvalid <= 1'b0;
            rsel_ram2  <= 1'b0;
            rmask2     <= 8'd0;
            rdat2      <= 64'd0;
            reg_rdata  <= 64'd0;
        end else begin
            rv1        <= rd;
            rv2        <= rv1;
            reg_rvalid <= rv2;
            rsel_ram2  <= (ra1[17:10] == 8'h02);   // 0x00800 .. 0x00BFF
            rmask2     <= rmask_c;
            rdat2      <= rdat_c;
            reg_rdata  <= rsel_ram2 ? (ob_q & bmask2) : rdat2;
        end
    end

    // ---------------- state updates ----------------
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            busy      <= 1'b0;
            done      <= 1'b0;
            err_trunc <= 1'b0;
            err_over  <= 1'b0;
            err_len   <= 1'b0;
            op_dec    <= 1'b0;
            in_len    <= 64'd0;
            out_max   <= 64'd0;
            op_count  <= 64'd0;
            out_len   <= 13'd0;
        end else begin
            if (wr & a_inlen  & ~busy) in_len  <= reg_wdata;
            if (wr & a_outmax & ~busy) out_max <= reg_wdata;
            if (accept) begin
                busy      <= 1'b1;
                done      <= 1'b0;
                err_trunc <= 1'b0;
                err_over  <= 1'b0;
                err_len   <= 1'b0;
                op_dec    <= cmd_dec;
                out_len   <= 13'd0;
            end else if (reject) begin
                done      <= 1'b1;
                err_trunc <= 1'b0;
                err_over  <= 1'b0;
                err_len   <= 1'b1;
                op_dec    <= cmd_dec;
                out_len   <= 13'd0;
                op_count  <= op_count + 64'd1;
            end else if (eng_fin) begin
                busy      <= 1'b0;
                done      <= 1'b1;
                err_trunc <= eng_trunc;
                err_over  <= eng_over;
                out_len   <= eng_len;
                op_count  <= op_count + 64'd1;
            end
        end
    end
endmodule
