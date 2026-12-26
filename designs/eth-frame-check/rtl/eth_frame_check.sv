// eth_frame_check: Ethernet frame checker on the softreg shell (spec/architecture.md).
//
// The host writes a frame 8 bytes at a time (DATA, reg 1), ends it with END (reg 2, 0..7 tail bytes in wdata,
// count in wdata[59:56]); the unit runs a reflected CRC-32 (0xEDB88320, init 0xFFFFFFFF) over every byte of the
// frame, FCS included, and the FCS is correct when the register ends at the residue 0xDEBB20E3. Each frame goes to
// exactly one counter (runt > oversize > FCS error > good); LAST holds the last frame's length and flags.
//
// Pipeline (stage = register written at that edge, a write sampled at edge t):
//   A  edge t   : the write registered (decoded strobes, data, tail count)
//   B  edge t+1 : frame state (CRC, length, header bytes) updated; at END the frame's final CRC, length and flags
//                 are registered and the frame state returns to empty (a DATA at edge t+1 is the next frame's)
//   C  edge t+2 : classification registered (FCS compare, runt/oversize)
//   D  edge t+3 : counters and LAST written
// CTRL (clear) travels the same A->B->C->D stages as END, so a clear and an END apply in bus order.
// A read sampled at edge t is answered by rdata/rvalid registered at edge t (rvalid sampled high at edge t+1), from
// the state written at edges <= t-1: an END or CTRL at edge t_w is visible to a read at edge >= t_w + 4 (R-5: 8).
module eth_frame_check (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [31:0] ID_VALUE  = 32'h4554_4846;   // "ETHF"
    localparam logic [31:0] CRC_POLY  = 32'hEDB8_8320;   // reflected IEEE 802.3
    localparam logic [31:0] CRC_INIT  = 32'hFFFF_FFFF;
    localparam logic [31:0] CRC_RESID = 32'hDEBB_20E3;   // register after a frame with a correct FCS

    localparam logic [17:0] A_ID       = 18'd0;
    localparam logic [17:0] A_DATA     = 18'd1;
    localparam logic [17:0] A_END      = 18'd2;
    localparam logic [17:0] A_CTRL     = 18'd3;
    localparam logic [17:0] A_GOOD     = 18'd4;
    localparam logic [17:0] A_FCS_ERR  = 18'd5;
    localparam logic [17:0] A_RUNT     = 18'd6;
    localparam logic [17:0] A_OVERSIZE = 18'd7;
    localparam logic [17:0] A_LAST     = 18'd8;
    localparam logic [17:0] A_STATUS   = 18'd9;

    // ------------------------------------------------------------------ CRC: NB bytes, LSB of each byte first
    // Bit-serial definition, unrolled at elaboration into an XOR network (NB is a constant at every call).
    function automatic logic [31:0] crc_bytes(input logic [31:0] c, input logic [63:0] d, input int nb);
        logic [31:0] r;
        r = c;
        for (int i = 0; i < 64; i++) begin
            if (i < 8 * nb) begin
                if (r[0] ^ d[i]) r = (r >> 1) ^ CRC_POLY;
                else             r = r >> 1;
            end
        end
        return r;
    endfunction

    // ------------------------------------------------------------------ stage A: the write, registered
    logic        a_data, a_end, a_ctrl;
    logic [63:0] a_wdata;
    logic [2:0]  a_n;
    always_ff @(posedge clk) begin
        a_wdata <= reg_wdata;
        a_n     <= (reg_wdata[59:56] > 4'd7) ? 3'd7 : reg_wdata[58:56];
        if (!rst_n) begin
            a_data <= 1'b0;
            a_end  <= 1'b0;
            a_ctrl <= 1'b0;
        end else begin
            a_data <= reg_write && (reg_addr == A_DATA);
            a_end  <= reg_write && (reg_addr == A_END);
            a_ctrl <= reg_write && (reg_addr == A_CTRL) && reg_wdata[0];
        end
    end

    // ------------------------------------------------------------------ stage B: frame state
    logic [31:0] crc_q;        // CRC register of the frame being written
    logic [16:0] len_q;        // bytes written by DATA; bit 16 set: 65536 or more (held there)
    logic [47:0] h0_q;         // bytes 0..5 (captured from the frame's first DATA)
    logic [15:0] h1_q;         // bytes 12..13 (captured from its second DATA)

    // the END's tail: CRC over its first n bytes, for every n, then selected
    logic [31:0] tail_crc [8];
    always_comb
        for (int k = 0; k < 8; k++) tail_crc[k] = crc_bytes(crc_q, a_wdata, k);
    wire  [31:0] crc8 = crc_bytes(crc_q, a_wdata, 8);

    wire         len_big = len_q[16];
    wire  [16:0] end_len = len_big ? len_q : (len_q + {14'd0, a_n});       // L (bit 16: L > 65535)
    // header bytes as the END sees them: from the END's own data when they are in it
    wire  [47:0] e_h0    = (len_q == 17'd0) ? a_wdata[47:0]  : h0_q;
    wire  [15:0] e_h1    = (len_q == 17'd8) ? a_wdata[47:32] : h1_q;
    wire         e_ge6   = (end_len >= 17'd6);
    wire         e_bc    = e_ge6 && (e_h0 == 48'hFFFF_FFFF_FFFF);
    wire         e_mc    = e_ge6 && e_h0[0] && !(e_h0 == 48'hFFFF_FFFF_FFFF);
    wire         e_vlan  = (end_len >= 17'd14) && (e_h1 == 16'h0081);         // byte 12 = 0x81, byte 13 = 0x00

    logic        b_end, b_ctrl;
    logic [31:0] b_crc;
    logic [16:0] b_len;
    logic        b_bc, b_mc, b_vlan;
    always_ff @(posedge clk) begin
        if (a_end) begin
            b_crc  <= tail_crc[a_n];
            b_len  <= end_len;
            b_bc   <= e_bc;
            b_mc   <= e_mc;
            b_vlan <= e_vlan;
        end
        if (a_data) begin
            if (len_q == 17'd0) h0_q <= a_wdata[47:0];
            if (len_q == 17'd8) h1_q <= a_wdata[47:32];
        end
        if (!rst_n) begin
            crc_q  <= CRC_INIT;
            len_q  <= '0;
            b_end  <= 1'b0;
            b_ctrl <= 1'b0;
        end else begin
            b_end  <= a_end;
            b_ctrl <= a_ctrl;
            if (a_end) begin
                crc_q <= CRC_INIT;
                len_q <= '0;
            end else if (a_data) begin
                crc_q <= crc8;
                if (!len_big) len_q <= len_q + 17'd8;
            end
        end
    end

    // ------------------------------------------------------------------ stage C: classification
    wire         b_runt = (b_len < 17'd64);
    wire         b_over = b_len[16] || (b_len > (b_vlan ? 17'd1522 : 17'd1518));
    wire         b_fok  = (b_crc == CRC_RESID);
    wire  [1:0]  b_cls  = b_runt ? 2'd2 : b_over ? 2'd3 : !b_fok ? 2'd1 : 2'd0;

    logic        c_end, c_ctrl;
    logic [1:0]  c_cls;
    logic [15:0] c_len;
    logic        c_bc, c_mc, c_vlan;
    always_ff @(posedge clk) begin
        c_cls  <= b_cls;
        c_len  <= b_len[16] ? 16'hFFFF : b_len[15:0];
        c_bc   <= b_bc;
        c_mc   <= b_mc;
        c_vlan <= b_vlan;
        if (!rst_n) begin
            c_end  <= 1'b0;
            c_ctrl <= 1'b0;
        end else begin
            c_end  <= b_end;
            c_ctrl <= b_ctrl;
        end
    end

    // ------------------------------------------------------------------ stage D: counters and LAST
    logic [31:0] cnt_good, cnt_fcs, cnt_runt, cnt_over;
    logic [31:0] last_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_good <= '0;
            cnt_fcs  <= '0;
            cnt_runt <= '0;
            cnt_over <= '0;
            last_q   <= '0;
        end else begin
            if (c_ctrl) begin                      // c_ctrl and c_end are never set together (one write a cycle)
                cnt_good <= '0;
                cnt_fcs  <= '0;
                cnt_runt <= '0;
                cnt_over <= '0;
            end else if (c_end) begin
                if (c_cls == 2'd0) cnt_good <= cnt_good + 32'd1;
                if (c_cls == 2'd1) cnt_fcs  <= cnt_fcs  + 32'd1;
                if (c_cls == 2'd2) cnt_runt <= cnt_runt + 32'd1;
                if (c_cls == 2'd3) cnt_over <= cnt_over + 32'd1;
            end
            if (c_end)
                last_q <= {1'b1, 9'd0, c_cls, 1'b0, c_vlan, c_mc, c_bc, c_len};
        end
    end

    // ------------------------------------------------------------------ STATUS and the read port
    wire  [31:0] status = {(len_big ? 16'hFFFF : len_q[15:0]), 15'd0, (len_q != 17'd0)};

    logic [63:0] rd_mux;
    always_comb begin
        case (reg_addr)
            A_ID:       rd_mux = {32'd0, ID_VALUE};
            A_GOOD:     rd_mux = {32'd0, cnt_good};
            A_FCS_ERR:  rd_mux = {32'd0, cnt_fcs};
            A_RUNT:     rd_mux = {32'd0, cnt_runt};
            A_OVERSIZE: rd_mux = {32'd0, cnt_over};
            A_LAST:     rd_mux = {32'd0, last_q};
            A_STATUS:   rd_mux = {32'd0, status};
            default:    rd_mux = 64'd0;          // DATA, END, CTRL and every undefined index
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= '0;
        end else begin
            reg_rvalid <= reg_read;
            if (reg_read) reg_rdata <= rd_mux;
        end
    end
endmodule
