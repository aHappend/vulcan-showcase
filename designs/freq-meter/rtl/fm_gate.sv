// fm_gate: 闸门 gate_gen（spec/architecture.md 第 2 节第 2 块）
// 在重启沿 W 从配置寄存器（沿 W 之前的值，已通过范围检查）把 P、G 锁存进两个倒计数器；
// 输出 gate（寄存器输出，与 fm_src 的 sig 同拍对齐）和测量结束脉冲 fin。只有本模块读 P、G。
// 重启在沿 W：pcnt <= P，gcnt <= G，gate <= 0，active <= 1。
//   沿 W+1+t 之后 gate = 第 t 拍的闸门值（P <= t <= P+G-1 时为 1）；
//   沿 W+1+P+G 之后 fin = 1，恰好一拍（闸门最后一拍之后的一拍）。
module fm_gate (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        restart,
    input  logic [19:0] p,      // 0 .. 2^20-1
    input  logic [24:0] g,      // 1 .. 2^24
    output logic        gate,
    output logic        fin
);
    logic [19:0] pcnt;
    logic [24:0] gcnt;
    logic        active;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            pcnt   <= '0;
            gcnt   <= '0;
            active <= 1'b0;
            gate   <= 1'b0;
            fin    <= 1'b0;
        end else if (restart) begin
            pcnt   <= p;
            gcnt   <= g;
            active <= 1'b1;
            gate   <= 1'b0;
            fin    <= 1'b0;
        end else begin
            fin <= 1'b0;
            if (active) begin
                if (pcnt != '0) begin
                    pcnt <= pcnt - 20'd1;
                    gate <= 1'b0;
                end else if (gcnt != '0) begin
                    gcnt <= gcnt - 25'd1;
                    gate <= 1'b1;
                end else begin
                    gate   <= 1'b0;
                    fin    <= 1'b1;
                    active <= 1'b0;
                end
            end else begin
                gate <= 1'b0;
            end
        end
    end
endmodule
