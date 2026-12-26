// fp16_unit: binary16 add / sub / mul behind the softreg register bus.
// Register map and cycle rules: spec/architecture.md sections 2-4.
//   0 ID       RO  0x0000_0001_4650_3136
//   1 OPERANDS RW  [15:0] A, [31:16] B
//   2 CONTROL  RW  [2:0] OPCODE; a write is a start (accepted, rejected or ignored)
//   3 RESULT   RO  {B, A, 5'b0, OPC, 4'b0, NV, OF, UF, NX, R}
//   4 STATUS   RO  [0] BUSY, [1] DONE, [2] ERR
//   5 OPCOUNT  RO  [31:0] accepted starts, mod 2^32
// An accepted start on edge t writes RESULT, BUSY <= 0, DONE <= 1 on edge t+4.
module fp16_unit (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    localparam logic [63:0] ID_VALUE = 64'h0000_0001_4650_3136;

    localparam logic [17:0] A_ID       = 18'd0;
    localparam logic [17:0] A_OPERANDS = 18'd1;
    localparam logic [17:0] A_CONTROL  = 18'd2;
    localparam logic [17:0] A_RESULT   = 18'd3;
    localparam logic [17:0] A_STATUS   = 18'd4;
    localparam logic [17:0] A_OPCOUNT  = 18'd5;

    logic [31:0] operands;
    logic [2:0]  control;
    logic [63:0] result;
    logic        busy, done, err;
    logic [31:0] opcount;

    // operands and opcode of the operation in flight, latched at the start
    logic [15:0] lat_a, lat_b;
    logic [1:0]  lat_op;
    // stage valid bits: vld[0] set on the start edge t, vld[3] on t+3
    logic [3:0]  vld;

    logic        wr_control, op_defined, accept, reject;

    always_comb begin
        wr_control = reg_write && (reg_addr == A_CONTROL);
        op_defined = (reg_wdata[2:0] == 3'd1) || (reg_wdata[2:0] == 3'd2)
                  || (reg_wdata[2:0] == 3'd3);
        accept     = wr_control && !busy && op_defined;
        reject     = wr_control && !busy && !op_defined;
    end

    // datapath: three register stages inside, the fourth is RESULT
    logic [15:0] core_r;
    logic        core_nv, core_of, core_uf, core_nx;

    fp16_core u_core (
        .clk   (clk),
        .rst_n (rst_n),
        .a     (lat_a),
        .b     (lat_b),
        .op    (lat_op),
        .r     (core_r),
        .nv    (core_nv),
        .of    (core_of),
        .uf    (core_uf),
        .nx    (core_nx)
    );

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            operands <= 32'd0;
            control  <= 3'd0;
            result   <= 64'd0;
            busy     <= 1'b0;
            done     <= 1'b0;
            err      <= 1'b0;
            opcount  <= 32'd0;
            lat_a    <= 16'd0;
            lat_b    <= 16'd0;
            lat_op   <= 2'd0;
            vld      <= 4'd0;
        end else begin
            vld <= {vld[2:0], accept};

            if (reg_write && (reg_addr == A_OPERANDS))
                operands <= reg_wdata[31:0];

            if (accept) begin
                control <= reg_wdata[2:0];
                busy    <= 1'b1;
                done    <= 1'b0;
                err     <= 1'b0;
                opcount <= opcount + 32'd1;
                lat_a   <= operands[15:0];
                lat_b   <= operands[31:16];
                lat_op  <= reg_wdata[1:0];
            end else if (reject) begin
                control <= reg_wdata[2:0];
                err     <= 1'b1;
            end

            // completion on edge t+4 (BUSY is 1 there, so no start coincides)
            if (vld[3]) begin
                result <= {lat_b, lat_a, 5'd0, 1'b0, lat_op, 4'd0,
                           core_nv, core_of, core_uf, core_nx, core_r};
                busy   <= 1'b0;
                done   <= 1'b1;
            end
        end
    end

    // read port: one cycle, value before the edge, driven from flip-flops
    logic [63:0] rd_mux;

    always_comb begin
        case (reg_addr)
            A_ID:       rd_mux = ID_VALUE;
            A_OPERANDS: rd_mux = {32'd0, operands};
            A_CONTROL:  rd_mux = {61'd0, control};
            A_RESULT:   rd_mux = result;
            A_STATUS:   rd_mux = {61'd0, err, done, busy};
            A_OPCOUNT:  rd_mux = {32'd0, opcount};
            default:    rd_mux = 64'd0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            reg_rvalid <= reg_read;
            if (reg_read)
                reg_rdata <= rd_mux;
        end
    end

endmodule
