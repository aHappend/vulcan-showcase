// shifter32_core: 32 位桶形移位核（spec/architecture.md §2、§6）
//
// 输入寄存器（a/b/shamt/op 端口直接进触发器 D），输出寄存器 32 位（result 直接是 Q），
// 中间纯组合：一个 63 位 -> 32 位的右漏斗，6 种操作共用，移位量直接是 s：
//   x = {hi[30:0], lo}，y = (x >> s)[31:0]，result = left ? rev(y) : y
//   SLL : hi = 0,          lo = rev(A)   rev(SLL(A,s)) = SRL(rev(A),s)
//   SRL : hi = 0,          lo = A
//   SRA : hi = {32{A[31]}}, lo = A
//   ROL : hi = lo = rev(A)               rev(ROL(A,s)) = ROR(rev(A),s)
//   ROR : hi = lo = A
//   FSR : hi = A,          lo = B
//   6、7: hi = lo = 0，结果 0
//   left = (op == SLL) || (op == ROL)；s <= 31，所以 hi[31] 永远用不到，网络只接 63 位。
// 没有复位：每拍无条件装入。在沿 k 采样的输入，结果在沿 k+1 被输出寄存器采样。
//
// 扇出：op 在输入寄存器里存 NOP+1 份（每份都每拍从 op 端口无条件装入，端口行为不变）：
// 第 0..NOP-1 份各管操作数选择的约 1/NOP 位，第 NOP 份只管输出端的 left。
// (* keep *) 写在 always 块上，Yosys 才不把相同的副本合并（写在信号声明上没用）。
module shifter32_core (
    input  logic        clk,
    input  logic [31:0] a,
    input  logic [31:0] b,
    input  logic [4:0]  shamt,
    input  logic [2:0]  op,
    output logic [31:0] result
);

    localparam int NOP = 4;   // 操作数选择用的 op 副本数（另加 1 份给 left）

    // ---------------- 输入寄存器 ----------------
    logic [31:0] a_q, b_q;
    logic [4:0]  s_q;

    always_ff @(posedge clk) begin
        a_q <= a;
        b_q <= b;
        s_q <= shamt;
    end

    // op 的副本和各自的独热译码
    logic [NOP:0] sel_sll, sel_srl, sel_sra, sel_rol, sel_ror, sel_fsr;

    genvar c, i;
    generate
        for (c = 0; c <= NOP; c = c + 1) begin : g_op
            logic [2:0] op_r;
            (* keep *) always_ff @(posedge clk) begin
                op_r <= op;
            end
            assign sel_sll[c] = (op_r == 3'd0);
            assign sel_srl[c] = (op_r == 3'd1);
            assign sel_sra[c] = (op_r == 3'd2);
            assign sel_rol[c] = (op_r == 3'd3);
            assign sel_ror[c] = (op_r == 3'd4);
            assign sel_fsr[c] = (op_r == 3'd5);
        end
    endgenerate

    // ---------------- 漏斗输入 x63 = {hi[30:0], lo} ----------------
    logic [31:0] a_rev;
    generate
        for (i = 0; i < 32; i = i + 1) begin : g_arev
            assign a_rev[i] = a_q[31 - i];
        end
    endgenerate

    logic [62:0] v_sll, v_srl, v_sra, v_rol, v_ror, v_fsr;
    assign v_sll = {31'b0, a_rev};
    assign v_srl = {31'b0, a_q};
    assign v_sra = {{31{a_q[31]}}, a_q};
    assign v_rol = {a_rev[30:0], a_rev};
    assign v_ror = {a_q[30:0], a_q};
    assign v_fsr = {a_q[30:0], b_q};

    logic [62:0] x63;
    generate
        for (i = 0; i < 63; i = i + 1) begin : g_in
            localparam int CI = (i * NOP) / 63;   // 这一位用第 CI 份 op 副本
            assign x63[i] = (sel_sll[CI] & v_sll[i]) | (sel_srl[CI] & v_srl[i]) |
                            (sel_sra[CI] & v_sra[i]) | (sel_rol[CI] & v_rol[i]) |
                            (sel_ror[CI] & v_ror[i]) | (sel_fsr[CI] & v_fsr[i]);
        end
    endgenerate

    // ---------------- 右漏斗：每级右移 2^k 或不移，位宽逐级收窄 ----------------
    logic [46:0] x16;
    logic [38:0] x8;
    logic [34:0] x4;
    logic [32:0] x2;
    logic [31:0] x1;

    assign x16 = s_q[4] ? x63[62:16] : x63[46:0];
    assign x8  = s_q[3] ? x16[46:8]  : x16[38:0];
    assign x4  = s_q[2] ? x8[38:4]   : x8[34:0];
    assign x2  = s_q[1] ? x4[34:2]   : x4[32:0];
    assign x1  = s_q[0] ? x2[32:1]   : x2[31:0];

    // ---------------- 左移类把结果反转回来，进输出寄存器 ----------------
    logic [31:0] x1_rev;
    generate
        for (i = 0; i < 32; i = i + 1) begin : g_xrev
            assign x1_rev[i] = x1[31 - i];
        end
    endgenerate

    logic left;
    assign left = sel_sll[NOP] | sel_rol[NOP];

    always_ff @(posedge clk) begin
        result <= left ? x1_rev : x1;
    end

endmodule
