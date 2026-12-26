// rr_arbiter: register-mapped 8-requester round-robin arbiter for the longspeak-a10 softreg shell.
// Order 20261225-76e6a6; built to spec/architecture.md (bus rules W1/W2/R1..R6, register map in section 3).
//
// Register map (64-bit registers, reg_addr is a register index decoded at all 18 bits):
//   0      REQ    r/w  [7:0] request mask                          reset 0
//   1      STEP   w    one arbitration, data ignored; reads 0
//   2      CLEAR  w    PTR=0, counters=0, GRANT=0, LAST=0; reads 0
//   3      GRANT  r    [7:0] one-hot grant of the latest STEP, [8] valid   reset 0
//   4      LAST   r    [2:0] index of the latest grant                     reset 0
//   8+i    COUNTi r    [31:0] grant counter of requester i                 reset 0
//   others        r    0; writes ignored
// Read latency is fixed at 1 cycle: reg_rvalid/reg_rdata are registered at the read edge from the state
// that the writes of earlier edges left (a write at the same edge is not seen by that read).
module rr_arbiter (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    localparam logic [17:0] A_REQ   = 18'd0;
    localparam logic [17:0] A_STEP  = 18'd1;
    localparam logic [17:0] A_CLEAR = 18'd2;
    // Read indices (GRANT 3, LAST 4, COUNTi 8+i) are decoded in the read mux below.

    // ---------------------------------------------------------------- state
    logic [7:0]  req_q;
    logic [2:0]  ptr_q;
    logic [8:0]  grant_q;     // [8] valid, [7:0] one-hot
    logic [2:0]  last_q;
    logic [31:0] count_q [8];

    // ---------------------------------------------------------------- write decode
    wire wr_req   = reg_write && (reg_addr == A_REQ);
    wire wr_step  = reg_write && (reg_addr == A_STEP);
    wire wr_clear = reg_write && (reg_addr == A_CLEAR);

    // ---------------------------------------------------------------- arbitration (combinational)
    // g = first index in PTR, PTR+1, ..., PTR+7 (mod 8) whose REQ bit is set.
    logic       pick_found;
    logic [2:0] pick_idx;

    always_comb begin
        pick_found = 1'b0;
        pick_idx   = 3'd0;
        for (int k = 0; k < 8; k++) begin
            logic [2:0] idx;
            idx = ptr_q + 3'(k);
            if (!pick_found && req_q[idx]) begin
                pick_found = 1'b1;
                pick_idx   = idx;
            end
        end
    end

    // ---------------------------------------------------------------- state update
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            req_q   <= 8'd0;
            ptr_q   <= 3'd0;
            grant_q <= 9'd0;
            last_q  <= 3'd0;
            for (int i = 0; i < 8; i++) count_q[i] <= 32'd0;
        end else begin
            if (wr_req) req_q <= reg_wdata[7:0];
            if (wr_clear) begin
                ptr_q   <= 3'd0;
                grant_q <= 9'd0;
                last_q  <= 3'd0;
                for (int i = 0; i < 8; i++) count_q[i] <= 32'd0;
            end else if (wr_step) begin
                if (pick_found) begin
                    grant_q           <= {1'b1, 8'(1) << pick_idx};
                    last_q            <= pick_idx;
                    ptr_q             <= pick_idx + 3'd1;
                    count_q[pick_idx] <= count_q[pick_idx] + 32'd1;
                end else begin
                    grant_q <= 9'd0;
                end
            end
        end
    end

    // ---------------------------------------------------------------- read path (latency 1)
    logic [63:0] rd_mux;

    always_comb begin
        rd_mux = 64'd0;
        if (reg_addr[17:4] == 14'd0) begin
            if (reg_addr[3]) begin
                rd_mux = {32'd0, count_q[reg_addr[2:0]]};
            end else begin
                case (reg_addr[2:0])
                    3'd0:    rd_mux = {56'd0, req_q};
                    3'd3:    rd_mux = {55'd0, grant_q};
                    3'd4:    rd_mux = {61'd0, last_q};
                    default: rd_mux = 64'd0;
                endcase
            end
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            reg_rvalid <= reg_read;
            if (reg_read) reg_rdata <= rd_mux;
        end
    end

    // reg_wdata[63:8] carries nothing for any register.
    wire unused_ok = &{1'b0, reg_wdata[63:8]};

endmodule
