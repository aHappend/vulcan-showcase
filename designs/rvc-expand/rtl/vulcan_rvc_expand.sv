`timescale 1ns/1ps
// vulcan_rvc_expand: the RISC-V compressed-instruction expander (the "C" extension 2.0, RISC-V Unprivileged ISA
// 20191213 chapter 16): a 16-bit instruction in, the 32-bit instruction it expands to out, or illegal.
//   XLEN = 32: RV32C (C.JAL at quadrant 1 / funct3 001; C.FLW / C.FSW / C.FLWSP / C.FSWSP with F_EXT; shift amounts
//              with bit 5 set are illegal; C.SUBW / C.ADDW illegal); XLEN = 64: RV64C (C.ADDIW, C.LD / C.SD /
//              C.LDSP / C.SDSP, C.SUBW / C.ADDW, 6-bit shift amounts).
//   F_EXT = 1: the single-precision load / store slots (RV32 only); D_EXT = 1: C.FLD / C.FSD / C.FLDSP / C.FSDSP.
//   Without the extension those slots are illegal.
// The expansion is the one the chapter's tables state, register for register and bit for bit, HINTs included (C.NOP
// with an immediate, C.ADDI with immediate 0, C.LI / C.LUI / C.MV / C.ADD / C.SLLI with rd = x0, shift amount 0:
// the literal expansion, itself a 32-bit HINT). illegal = 1 for the reserved encodings (C.ADDI4SPN, C.ADDI16SP and
// C.LUI with a zero immediate, C.LWSP / C.LDSP with rd = x0, C.JR with rs1 = x0, C.ADDIW with rd = x0, quadrant 0
// funct3 100, the reserved quadrant 1 arithmetic slots), the slots of absent extensions, RV32 shift amounts >= 32,
// and a halfword with bits [1:0] = 11 (the first half of a 32-bit instruction, not an RVC encoding); insn32 is then
// 0 (itself an illegal 32-bit instruction). Combinational: insn32 and illegal follow insn16 in the same cycle.
module vulcan_rvc_expand #(
    parameter integer XLEN = 64,
    parameter integer F_EXT = 0,
    parameter integer D_EXT = 0
) (
    input wire [15:0] insn16,
    output wire [31:0] insn32,
    output wire illegal
);
    initial begin
        if (XLEN != 32 && XLEN != 64) $fatal(1, "PARAMETER ERROR: XLEN must be 32 or 64");
        if (F_EXT != 0 && F_EXT != 1) $fatal(1, "PARAMETER ERROR: F_EXT must be 0 or 1");
        if (D_EXT != 0 && D_EXT != 1) $fatal(1, "PARAMETER ERROR: D_EXT must be 0 or 1");
    end
    localparam RV64 = XLEN == 64;
    reg [31:0] expanded;
    reg bad;
    wire [4:0] rd = insn16[11:7];
    wire [4:0] rs2 = insn16[6:2];
    wire [4:0] rdp = {2'b01, insn16[4:2]};            // rd' / rs2' (x8..x15)
    wire [4:0] rs1p = {2'b01, insn16[9:7]};           // rs1' / rd'
    wire [11:0] imm6 = {{6{insn16[12]}}, insn16[12], insn16[6:2]};     // the sign-extended 6-bit immediate
    wire [5:0] shamt = {insn16[12], insn16[6:2]};
    // the immediates of the chapter's formats
    wire [11:0] addi4spn = {2'b0, insn16[10:7], insn16[12:11], insn16[5], insn16[6], 2'b0};
    wire [11:0] off_w = {5'b0, insn16[5], insn16[12:10], insn16[6], 2'b0};          // C.LW / C.SW / C.FLW / C.FSW
    wire [11:0] off_d = {4'b0, insn16[6:5], insn16[12:10], 3'b0};                    // C.LD / C.SD / C.FLD / C.FSD
    wire [11:0] off_lwsp = {4'b0, insn16[3:2], insn16[12], insn16[6:4], 2'b0};       // C.LWSP / C.FLWSP
    wire [11:0] off_ldsp = {3'b0, insn16[4:2], insn16[12], insn16[6:5], 3'b0};       // C.LDSP / C.FLDSP
    wire [11:0] off_swsp = {4'b0, insn16[8:7], insn16[12:9], 2'b0};                  // C.SWSP / C.FSWSP
    wire [11:0] off_sdsp = {3'b0, insn16[9:7], insn16[12:10], 3'b0};                 // C.SDSP / C.FSDSP
    wire [11:0] addi16sp = {{2{insn16[12]}}, insn16[12], insn16[4:3], insn16[5], insn16[2], insn16[6], 4'b0};
    wire [19:0] lui_imm = {{14{insn16[12]}}, insn16[12], insn16[6:2]};
    wire [20:0] j_off = {{9{insn16[12]}}, insn16[12], insn16[8], insn16[10:9], insn16[6], insn16[7], insn16[2],
                         insn16[11], insn16[5:3], 1'b0};
    wire [12:0] b_off = {{4{insn16[12]}}, insn16[12], insn16[6:5], insn16[2], insn16[11:10], insn16[4:3], 1'b0};

    function automatic [31:0] enc_i(input [11:0] imm, input [4:0] rs1, input [2:0] f3, input [4:0] rdx,
                                    input [6:0] opc);
        enc_i = {imm, rs1, f3, rdx, opc};
    endfunction
    function automatic [31:0] enc_s(input [11:0] imm, input [4:0] rs2x, input [4:0] rs1, input [2:0] f3,
                                    input [6:0] opc);
        enc_s = {imm[11:5], rs2x, rs1, f3, imm[4:0], opc};
    endfunction
    function automatic [31:0] enc_r(input [6:0] f7, input [4:0] rs2x, input [4:0] rs1, input [2:0] f3,
                                    input [4:0] rdx, input [6:0] opc);
        enc_r = {f7, rs2x, rs1, f3, rdx, opc};
    endfunction
    function automatic [31:0] enc_j(input [20:0] off, input [4:0] rdx);
        enc_j = {off[20], off[10:1], off[11], off[19:12], rdx, 7'h6f};
    endfunction
    function automatic [31:0] enc_b(input [12:0] off, input [4:0] rs1, input [2:0] f3);
        enc_b = {off[12], off[10:5], 5'd0, rs1, f3, off[4:1], off[11], 7'h63};
    endfunction

    always @* begin
        expanded = 32'h0;
        bad = 1'b0;
        case (insn16[1:0])
            2'b00: case (insn16[15:13])
                3'b000: begin                                                       // C.ADDI4SPN
                    bad = addi4spn == 12'd0;
                    expanded = enc_i(addi4spn, 5'd2, 3'b000, rdp, 7'h13);
                end
                3'b001: begin                                                       // C.FLD
                    bad = D_EXT == 0;
                    expanded = enc_i(off_d, rs1p, 3'b011, rdp, 7'h07);
                end
                3'b010: expanded = enc_i(off_w, rs1p, 3'b010, rdp, 7'h03);          // C.LW
                3'b011: begin
                    if (RV64) expanded = enc_i(off_d, rs1p, 3'b011, rdp, 7'h03);    // C.LD
                    else begin                                                      // C.FLW
                        bad = F_EXT == 0;
                        expanded = enc_i(off_w, rs1p, 3'b010, rdp, 7'h07);
                    end
                end
                3'b101: begin                                                       // C.FSD
                    bad = D_EXT == 0;
                    expanded = enc_s(off_d, rdp, rs1p, 3'b011, 7'h27);
                end
                3'b110: expanded = enc_s(off_w, rdp, rs1p, 3'b010, 7'h23);          // C.SW
                3'b111: begin
                    if (RV64) expanded = enc_s(off_d, rdp, rs1p, 3'b011, 7'h23);    // C.SD
                    else begin                                                      // C.FSW
                        bad = F_EXT == 0;
                        expanded = enc_s(off_w, rdp, rs1p, 3'b010, 7'h27);
                    end
                end
                default: bad = 1'b1;                                                // 100: reserved
            endcase
            2'b01: case (insn16[15:13])
                3'b000: expanded = enc_i(imm6, rd, 3'b000, rd, 7'h13);              // C.ADDI / C.NOP
                3'b001: begin
                    if (RV64) begin                                                 // C.ADDIW
                        bad = rd == 5'd0;
                        expanded = enc_i(imm6, rd, 3'b000, rd, 7'h1b);
                    end else expanded = enc_j(j_off, 5'd1);                         // C.JAL
                end
                3'b010: expanded = enc_i(imm6, 5'd0, 3'b000, rd, 7'h13);            // C.LI
                3'b011: begin
                    if (rd == 5'd2) begin                                           // C.ADDI16SP
                        bad = addi16sp == 12'd0;
                        expanded = enc_i(addi16sp, 5'd2, 3'b000, 5'd2, 7'h13);
                    end else begin                                                  // C.LUI
                        bad = shamt == 6'd0;
                        expanded = {lui_imm, rd, 7'h37};
                    end
                end
                3'b100: case (insn16[11:10])
                    2'b00: begin                                                    // C.SRLI
                        bad = !RV64 && insn16[12];
                        expanded = enc_i({6'b000000, shamt}, rs1p, 3'b101, rs1p, 7'h13);
                    end
                    2'b01: begin                                                    // C.SRAI
                        bad = !RV64 && insn16[12];
                        expanded = enc_i({6'b010000, shamt}, rs1p, 3'b101, rs1p, 7'h13);
                    end
                    2'b10: expanded = enc_i(imm6, rs1p, 3'b111, rs1p, 7'h13);       // C.ANDI
                    default: begin
                        if (!insn16[12]) case (insn16[6:5])
                            2'b00: expanded = enc_r(7'h20, rdp, rs1p, 3'b000, rs1p, 7'h33);     // C.SUB
                            2'b01: expanded = enc_r(7'h00, rdp, rs1p, 3'b100, rs1p, 7'h33);     // C.XOR
                            2'b10: expanded = enc_r(7'h00, rdp, rs1p, 3'b110, rs1p, 7'h33);     // C.OR
                            default: expanded = enc_r(7'h00, rdp, rs1p, 3'b111, rs1p, 7'h33);   // C.AND
                        endcase else case (insn16[6:5])
                            2'b00: begin                                                        // C.SUBW
                                bad = !RV64;
                                expanded = enc_r(7'h20, rdp, rs1p, 3'b000, rs1p, 7'h3b);
                            end
                            2'b01: begin                                                        // C.ADDW
                                bad = !RV64;
                                expanded = enc_r(7'h00, rdp, rs1p, 3'b000, rs1p, 7'h3b);
                            end
                            default: bad = 1'b1;                                                // reserved
                        endcase
                    end
                endcase
                3'b101: expanded = enc_j(j_off, 5'd0);                              // C.J
                3'b110: expanded = enc_b(b_off, rs1p, 3'b000);                      // C.BEQZ
                default: expanded = enc_b(b_off, rs1p, 3'b001);                     // C.BNEZ
            endcase
            2'b10: case (insn16[15:13])
                3'b000: begin                                                       // C.SLLI
                    bad = !RV64 && insn16[12];
                    expanded = enc_i({6'b000000, shamt}, rd, 3'b001, rd, 7'h13);
                end
                3'b001: begin                                                       // C.FLDSP
                    bad = D_EXT == 0;
                    expanded = enc_i(off_ldsp, 5'd2, 3'b011, rd, 7'h07);
                end
                3'b010: begin                                                       // C.LWSP
                    bad = rd == 5'd0;
                    expanded = enc_i(off_lwsp, 5'd2, 3'b010, rd, 7'h03);
                end
                3'b011: begin
                    if (RV64) begin                                                 // C.LDSP
                        bad = rd == 5'd0;
                        expanded = enc_i(off_ldsp, 5'd2, 3'b011, rd, 7'h03);
                    end else begin                                                  // C.FLWSP
                        bad = F_EXT == 0;
                        expanded = enc_i(off_lwsp, 5'd2, 3'b010, rd, 7'h07);
                    end
                end
                3'b100: begin
                    if (!insn16[12]) begin
                        if (rs2 == 5'd0) begin                                      // C.JR
                            bad = rd == 5'd0;
                            expanded = enc_i(12'd0, rd, 3'b000, 5'd0, 7'h67);
                        end else expanded = enc_r(7'h00, rs2, 5'd0, 3'b000, rd, 7'h33);   // C.MV
                    end else if (rs2 == 5'd0) begin
                        if (rd == 5'd0) expanded = 32'h00100073;                    // C.EBREAK
                        else expanded = enc_i(12'd0, rd, 3'b000, 5'd1, 7'h67);      // C.JALR
                    end else expanded = enc_r(7'h00, rs2, rd, 3'b000, rd, 7'h33);   // C.ADD
                end
                3'b101: begin                                                       // C.FSDSP
                    bad = D_EXT == 0;
                    expanded = enc_s(off_sdsp, rs2, 5'd2, 3'b011, 7'h27);
                end
                3'b110: expanded = enc_s(off_swsp, rs2, 5'd2, 3'b010, 7'h23);       // C.SWSP
                default: begin
                    if (RV64) expanded = enc_s(off_sdsp, rs2, 5'd2, 3'b011, 7'h23); // C.SDSP
                    else begin                                                      // C.FSWSP
                        bad = F_EXT == 0;
                        expanded = enc_s(off_swsp, rs2, 5'd2, 3'b010, 7'h27);
                    end
                end
            endcase
            default: bad = 1'b1;                                                    // 11: not an RVC encoding
        endcase
        if (bad) expanded = 32'h0;
    end
    assign insn32 = expanded;
    assign illegal = bad;
endmodule
