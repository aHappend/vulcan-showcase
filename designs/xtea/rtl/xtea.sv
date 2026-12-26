// xtea: XTEA (Needham & Wheeler 1997, 32 rounds) en/decryption unit on the
// LongsPeak softreg shell. Register map and edge-by-edge timing: spec/architecture.md
// sections 3 and 4; micro-architecture: notes/design.md.
//
// One half-round per clock: a start accepted at edge t0 loads the working
// registers; edges t0+1 .. t0+64 each compute one half-round (cnt = 0 .. 63);
// at edge t0+64 RESULT takes the result, BUSY falls and DONE rises (L = 64),
// so a STATUS read sampled at edge t0+65 is the first to see DONE (N = 65).

module xtea (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    localparam logic [31:0] DELTA    = 32'h9E37_79B9;
    localparam logic [31:0] DEC_SUM0 = 32'hC6EF_3720;   // DELTA * 32 mod 2^32

    localparam logic [17:0] A_KEY_HI  = 18'd0;
    localparam logic [17:0] A_KEY_LO  = 18'd1;
    localparam logic [17:0] A_DATA_IN = 18'd2;
    localparam logic [17:0] A_CTRL    = 18'd3;
    localparam logic [17:0] A_STATUS  = 18'd4;
    localparam logic [17:0] A_RESULT  = 18'd5;

    // ---------------------------------------------------------------- host registers
    logic [63:0] key_hi_q, key_lo_q, data_in_q, result_q;
    logic        busy_q, done_q;

    // ---------------------------------------------------------------- working registers
    logic [31:0] k0_q, k1_q, k2_q, k3_q;   // key words, latched at start
    logic [31:0] v0_q, v1_q, sum_q;
    logic        mode_q;                   // 0 encrypt, 1 decrypt
    logic [5:0]  cnt_q;                    // half-round index 0 .. 63

    wire wr_ctrl  = reg_write && (reg_addr == A_CTRL);
    wire start_ok = wr_ctrl && reg_wdata[0] && !busy_q;   // ignored while busy
    wire last     = (cnt_q == 6'd63);

    // ---------------------------------------------------------------- one half-round
    // sel = 0: v0 is updated from v1, key index sum[1:0]
    // sel = 1: v1 is updated from v0, key index sum[12:11]
    // encrypt: cnt even -> sel 0 (then sum += delta), cnt odd -> sel 1
    // decrypt: cnt even -> sel 1 (then sum -= delta), cnt odd -> sel 0
    logic        sel;
    logic [1:0]  kidx;
    logic [31:0] src, dst, kw, fmix, mixed, dst_n, v0_n, v1_n, sum_n;

    always_comb begin
        sel   = mode_q ^ cnt_q[0];
        src   = sel ? v0_q : v1_q;
        dst   = sel ? v1_q : v0_q;
        kidx  = sel ? sum_q[12:11] : sum_q[1:0];
        case (kidx)
            2'd0:    kw = k0_q;
            2'd1:    kw = k1_q;
            2'd2:    kw = k2_q;
            default: kw = k3_q;
        endcase
        fmix  = ((src << 4) ^ (src >> 5)) + src;
        mixed = fmix ^ (sum_q + kw);
        dst_n = mode_q ? (dst - mixed) : (dst + mixed);
        v0_n  = sel ? v0_q  : dst_n;
        v1_n  = sel ? dst_n : v1_q;
        if (cnt_q[0])
            sum_n = sum_q;
        else
            sum_n = mode_q ? (sum_q - DELTA) : (sum_q + DELTA);
    end

    // ---------------------------------------------------------------- control and datapath
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            key_hi_q  <= '0;
            key_lo_q  <= '0;
            data_in_q <= '0;
            result_q  <= '0;
            busy_q    <= 1'b0;
            done_q    <= 1'b0;
        end else begin
            if (reg_write) begin
                case (reg_addr)
                    A_KEY_HI:  key_hi_q  <= reg_wdata;
                    A_KEY_LO:  key_lo_q  <= reg_wdata;
                    A_DATA_IN: data_in_q <= reg_wdata;
                    default: ;
                endcase
            end
            if (start_ok) begin
                busy_q <= 1'b1;
                done_q <= 1'b0;
            end else if (busy_q && last) begin
                busy_q   <= 1'b0;
                done_q   <= 1'b1;
                result_q <= {v0_n, v1_n};
            end
        end
    end

    // working registers need no reset: they are only looked at while busy_q,
    // and every accepted start loads all of them.
    always_ff @(posedge clk) begin
        if (start_ok) begin
            k0_q   <= key_hi_q[63:32];
            k1_q   <= key_hi_q[31:0];
            k2_q   <= key_lo_q[63:32];
            k3_q   <= key_lo_q[31:0];
            v0_q   <= data_in_q[63:32];
            v1_q   <= data_in_q[31:0];
            mode_q <= reg_wdata[1];
            sum_q  <= reg_wdata[1] ? DEC_SUM0 : 32'h0;
            cnt_q  <= 6'd0;
        end else if (busy_q) begin
            v0_q  <= v0_n;
            v1_q  <= v1_n;
            sum_q <= sum_n;
            cnt_q <= cnt_q + 6'd1;
        end
    end

    // ---------------------------------------------------------------- read port
    // A read sampled at edge t answers in the cycle after it with the values
    // held before edge t; latency fixed at one cycle.
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= '0;
        end else begin
            reg_rvalid <= reg_read;
            if (reg_read) begin
                case (reg_addr)
                    A_KEY_HI:  reg_rdata <= key_hi_q;
                    A_KEY_LO:  reg_rdata <= key_lo_q;
                    A_DATA_IN: reg_rdata <= data_in_q;
                    A_STATUS:  reg_rdata <= {62'd0, done_q, busy_q};
                    A_RESULT:  reg_rdata <= result_q;
                    default:   reg_rdata <= '0;   // CTRL and every unused index
                endcase
            end
        end
    end

endmodule
