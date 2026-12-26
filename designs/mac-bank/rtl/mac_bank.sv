// mac_bank: 8-channel register-mapped multiply-accumulate bank (softreg role).
// spec/architecture.md is the contract for ports, reset, register map and timing.
//
// One in-order pipeline, one item per clk cycle, carrying the write and/or the read
// of that cycle (a same-cycle read and write share reg_addr and one item):
//   S0  registered inputs (valid bits reset synchronously)
//   S1  full 18-bit address decode; signed 32-bit MAC operands registered
//   S2  product a*b registered
//   S3  product registered again (DSP output pipeline); item's write applied at the
//       clock edge that ends S3 (ACC/CNT/GLOBAL_OPS are the registers themselves)
//   S4  read item: selects from the state registers, which hold every write of
//       items up to and including its own and none after it (snapshot of spec §4)
//   OUT reg_rdata / reg_rvalid registered
// Read latency R = 5: a read sampled (reg_read = 1) at rising edge t drives reg_rvalid = 1
// (with reg_rdata) from rising edge t+5 to t+6; the shell captures it at edge t+6.

module mac_bank (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    localparam logic [63:0] ID_VALUE = 64'h4D41_4342_414E_4B01;

    // read source kinds
    localparam logic [2:0] RS_ZERO = 3'd0;
    localparam logic [2:0] RS_ID   = 3'd1;
    localparam logic [2:0] RS_GOPS = 3'd2;
    localparam logic [2:0] RS_ACC  = 3'd3;
    localparam logic [2:0] RS_CNT  = 3'd4;

    // ---------------------------------------------------------------- S0
    logic        s0_wr, s0_rd;
    logic [17:0] s0_addr;
    logic [63:0] s0_wdata;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s0_wr <= 1'b0;
            s0_rd <= 1'b0;
        end else begin
            s0_wr <= reg_write;
            s0_rd <= reg_read;
        end
        s0_addr  <= reg_addr;
        s0_wdata <= reg_wdata;
    end

    // ---------------------------------------------------------------- decode (S0 -> S1)
    logic       d_hi_zero;
    logic       d_add, d_mac, d_clr;
    logic [2:0] d_rsel;

    always_comb begin
        d_hi_zero = (s0_addr[17:6] == 12'd0);
        d_add  = s0_wr && d_hi_zero && (s0_addr[5:3] == 3'b010);   // 0x10..0x17
        d_mac  = s0_wr && d_hi_zero && (s0_addr[5:3] == 3'b011);   // 0x18..0x1F
        d_clr  = s0_wr && d_hi_zero && (s0_addr[5:0] == 6'h02);    // 0x02
        d_rsel = RS_ZERO;
        if (d_hi_zero) begin
            if      (s0_addr[5:0] == 6'h00)  d_rsel = RS_ID;
            else if (s0_addr[5:0] == 6'h01)  d_rsel = RS_GOPS;
            else if (s0_addr[5:3] == 3'b100) d_rsel = RS_ACC;      // 0x20..0x27
            else if (s0_addr[5:3] == 3'b101) d_rsel = RS_CNT;      // 0x28..0x2F
        end
    end

    // ---------------------------------------------------------------- S1
    logic               s1_add, s1_mac, s1_clr, s1_rd;
    logic [2:0]         s1_rsel;
    logic [2:0]         s1_ch;
    logic [63:0]        s1_wdata;
    logic signed [31:0] s1_a, s1_b;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s1_add <= 1'b0;
            s1_mac <= 1'b0;
            s1_clr <= 1'b0;
            s1_rd  <= 1'b0;
        end else begin
            s1_add <= d_add;
            s1_mac <= d_mac;
            s1_clr <= d_clr;
            s1_rd  <= s0_rd;
        end
        s1_rsel  <= d_rsel;
        s1_ch    <= s0_addr[2:0];
        s1_wdata <= s0_wdata;
        s1_a     <= $signed(s0_wdata[63:32]);
        s1_b     <= $signed(s0_wdata[31:0]);
    end

    // ---------------------------------------------------------------- S2
    logic               s2_add, s2_mac, s2_clr, s2_rd;
    logic [2:0]         s2_rsel;
    logic [2:0]         s2_ch;
    logic [63:0]        s2_wdata;
    logic signed [63:0] s2_prod;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s2_add <= 1'b0;
            s2_mac <= 1'b0;
            s2_clr <= 1'b0;
            s2_rd  <= 1'b0;
        end else begin
            s2_add <= s1_add;
            s2_mac <= s1_mac;
            s2_clr <= s1_clr;
            s2_rd  <= s1_rd;
        end
        s2_rsel  <= s1_rsel;
        s2_ch    <= s1_ch;
        s2_wdata <= s1_wdata;
        s2_prod  <= s1_a * s1_b;          // signed 32x32 -> exact signed 64
    end

    // ---------------------------------------------------------------- S3
    logic               s3_add, s3_mac, s3_clr, s3_rd;
    logic [2:0]         s3_rsel;
    logic [2:0]         s3_ch;
    logic [63:0]        s3_wdata;
    logic signed [63:0] s3_prod;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s3_add <= 1'b0;
            s3_mac <= 1'b0;
            s3_clr <= 1'b0;
            s3_rd  <= 1'b0;
        end else begin
            s3_add <= s2_add;
            s3_mac <= s2_mac;
            s3_clr <= s2_clr;
            s3_rd  <= s2_rd;
        end
        s3_rsel  <= s2_rsel;
        s3_ch    <= s2_ch;
        s3_wdata <= s2_wdata;
        s3_prod  <= s2_prod;
    end

    // ---------------------------------------------------------------- state update (end of S3)
    logic [63:0] acc  [8];
    logic [63:0] cnt  [8];
    logic [63:0] gops;

    logic [63:0] s3_operand;
    assign s3_operand = s3_mac ? 64'(s3_prod) : s3_wdata;

    logic [7:0] s3_clr_mask;
    assign s3_clr_mask = s3_wdata[7:0];

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            for (int i = 0; i < 8; i++) begin
                acc[i] <= 64'd0;
                cnt[i] <= 64'd0;
            end
            gops <= 64'd0;
        end else begin
            for (int i = 0; i < 8; i++) begin
                if ((s3_add || s3_mac) && (s3_ch == 3'(i))) begin
                    acc[i] <= acc[i] + s3_operand;
                    cnt[i] <= cnt[i] + 64'd1;
                end else if (s3_clr && s3_clr_mask[i]) begin
                    acc[i] <= 64'd0;
                    cnt[i] <= 64'd0;
                end
            end
            if (s3_add || s3_mac)
                gops <= gops + 64'd1;
        end
    end

    // ---------------------------------------------------------------- S4 (read item)
    logic       s4_rd;
    logic [2:0] s4_rsel;
    logic [2:0] s4_ch;

    always_ff @(posedge clk) begin
        if (!rst_n) s4_rd <= 1'b0;
        else        s4_rd <= s3_rd;
        s4_rsel <= s3_rsel;
        s4_ch   <= s3_ch;
    end

    logic [63:0] rd_mux;
    always_comb begin
        unique case (s4_rsel)
            RS_ID:   rd_mux = ID_VALUE;
            RS_GOPS: rd_mux = gops;
            RS_ACC:  rd_mux = acc[s4_ch];
            RS_CNT:  rd_mux = cnt[s4_ch];
            default: rd_mux = 64'd0;
        endcase
    end

    // ---------------------------------------------------------------- output
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            reg_rvalid <= s4_rd;
            reg_rdata  <= s4_rd ? rd_mux : 64'd0;
        end
    end

endmodule
