// alu32_ks_add: 32 位 Kogge-Stone 并行前缀加法器（结构写在 RTL 里，不依赖综合工具的 adder 选项）。
// sum = (a + b + cin) mod 2^32，cout 为第 32 位的进位。
// 进位输入并进第 0 位的生成信号：g0[0] = maj(a0, b0, cin)，于是前缀 G[i:0] 就是进位 c[i+1]。
// 前缀网络 5 级（距离 1、2、4、8、16）。每级的生成/传播信号是带 (* keep *) 的独立线网：
// Yosys 把带 keep 的线网当作 abc 子网表的边界，abc 因此不能把前缀树跨级重构成行波进位链
// （本 home 订单 20261225-71936e 的经验：不加 keep 时 Kogge-Stone 被映射成 maj3 行波链）。
module alu32_ks_add (
    input  logic [31:0] a,
    input  logic [31:0] b,
    input  logic        cin,
    output logic [31:0] sum,
    output logic        cout
);
    // 一级前缀合并：距离 d 的黑格 (g,p)[i] = (g[i] | p[i] & g[i-d], p[i] & p[i-d])，i < d 的位原样传下
    function automatic logic [63:0] ks_level(input logic [31:0] g, input logic [31:0] p, input int d);
        logic [31:0] go;
        logic [31:0] po;
        for (int i = 0; i < 32; i++) begin
            if (i >= d) begin
                go[i] = g[i] | (p[i] & g[i - d]);
                po[i] = p[i] & p[i - d];
            end else begin
                go[i] = g[i];
                po[i] = p[i];
            end
        end
        ks_level = {go, po};
    endfunction

    logic [31:0] hp;                       // 逐位传播 a ^ b（求和用）
    (* keep *) logic [31:0] g0, p0;
    (* keep *) logic [31:0] g1, p1;
    (* keep *) logic [31:0] g2, p2;
    (* keep *) logic [31:0] g3, p3;
    (* keep *) logic [31:0] g4, p4;
    (* keep *) logic [31:0] g5;
    logic [31:0] p5_unused;

    assign hp = a ^ b;
    assign g0 = {a[31:1] & b[31:1], (a[0] & b[0]) | (hp[0] & cin)};
    assign p0 = hp;

    assign {g1, p1}        = ks_level(g0, p0, 1);
    assign {g2, p2}        = ks_level(g1, p1, 2);
    assign {g3, p3}        = ks_level(g2, p2, 4);
    assign {g4, p4}        = ks_level(g3, p3, 8);
    assign {g5, p5_unused} = ks_level(g4, p4, 16);

    // g5[i] 是进入第 i+1 位的进位
    assign sum  = hp ^ {g5[30:0], cin};
    assign cout = g5[31];
endmodule
