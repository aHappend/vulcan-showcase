// cobs_feeder: sends bytes 0 .. len-1 of a 64-bit-word RAM (byte 8w+i is bits 8i+7:8i of word w) as a valid/ready
// byte stream, last on byte len-1. It drives the RAM's read address and takes its registered q (one edge latency).
//
// Timing: start (one edge) loads len; two edges later (ph 0, 1) the first word is in w and the next word's read is
// issued, then valid is high on every cycle until the last byte is taken: the word after w is always waiting in q
// (raddr = w's index + 1, read at least one edge before), so taking byte 7 of a word loads the next word into w at
// the same edge and there is no idle cycle at a word boundary. The RAM must not be written while it runs.
module cobs_feeder #(
    parameter int AW = 7,       // word address bits
    parameter int LW = 11       // length bits (len 1 .. 2**(LW-1))
) (
    input  logic          clk,
    input  logic          rst,
    input  logic          start,
    input  logic [LW-1:0] len,
    output logic          valid,
    input  logic          ready,
    output logic [7:0]    data,
    output logic          last,
    output logic          busy,
    output logic [AW-1:0] raddr,
    input  logic [63:0]   q
);
    logic          run;
    logic [1:0]    ph;
    logic [LW-1:0] pos, lenm1;
    logic [7:0][7:0] w;

    assign valid = run && ph == 2'd2;
    assign data  = w[pos[2:0]];
    assign last  = pos == lenm1;
    assign busy  = run;
    wire take = valid && ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            run   <= 1'b0;
            ph    <= 2'd0;
            pos   <= '0;
            lenm1 <= '0;
            raddr <= '0;
            w     <= '0;
        end else if (start) begin
            run   <= 1'b1;
            ph    <= 2'd0;
            pos   <= '0;
            lenm1 <= len - 1'b1;
            raddr <= '0;
        end else if (run) begin
            case (ph)
                2'd0: begin         // q <= mem[0] at this edge
                    raddr <= {{(AW-1){1'b0}}, 1'b1};
                    ph    <= 2'd1;
                end
                2'd1: begin         // q holds word 0; q <= mem[1] at this edge
                    w  <= q;
                    ph <= 2'd2;
                end
                default: begin
                    if (take) begin
                        pos <= pos + 1'b1;
                        if (last) begin
                            run <= 1'b0;
                        end else if (pos[2:0] == 3'd7) begin
                            w     <= q;
                            raddr <= raddr + 1'b1;
                        end
                    end
                end
            endcase
        end
    end
endmodule
