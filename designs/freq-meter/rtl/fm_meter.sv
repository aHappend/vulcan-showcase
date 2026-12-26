// fm_meter: 频率计 meter（spec/architecture.md 第 2 节第 3 块）
// 输入只有 sig、gate 两位和重启脉冲；不读 N、H、H2、P、G（端口上没有它们）。
// 每个沿处理一拍：用本拍的 sig、gate 和上一拍的 sig（sp）判断边沿。
//   上升沿 rise = sig & ~sp，下降沿 fall = ~sig & sp（记在第一拍低电平上）。
//   rise & gate：计数 +1。
//   rise：宽度计数器 wcnt <= 1，inpulse <= gate（上升沿是否在闸门内）；
//   sig 高且非上升沿：wcnt + 1；
//   fall & gate & inpulse：完整脉冲，宽度 = wcnt，比较更新 maxw / minw，any <= 1。
// 重启（沿 W）：全部清零，sp <= 0（重启前一拍按低电平算）。
// 输出是累加器本身（寄存器）；顶层在 fin 之后的沿把它们装入结果寄存器。
module fm_meter (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        restart,
    input  logic        sig,
    input  logic        gate,
    output logic [23:0] cnt,    // 闸门内上升沿个数（<= 2^23）
    output logic [19:0] maxw,   // 最长完整脉冲宽度（any=0 时为 0）
    output logic [19:0] minw,   // 最短完整脉冲宽度（any=0 时为 0）
    output logic        any     // 至少有一个完整脉冲
);
    logic        sp;
    logic        inpulse;
    logic [19:0] wcnt;

    logic rise, fall;
    assign rise = sig & ~sp;
    assign fall = ~sig & sp;

    always_ff @(posedge clk) begin
        if (!rst_n || restart) begin
            sp      <= 1'b0;
            inpulse <= 1'b0;
            wcnt    <= '0;
            cnt     <= '0;
            maxw    <= '0;
            minw    <= '0;
            any     <= 1'b0;
        end else begin
            sp <= sig;
            if (rise && gate)
                cnt <= cnt + 24'd1;
            if (rise) begin
                wcnt    <= 20'd1;
                inpulse <= gate;
            end else if (sig) begin
                wcnt <= wcnt + 20'd1;
            end
            if (fall) begin
                inpulse <= 1'b0;
                if (gate && inpulse) begin
                    any <= 1'b1;
                    if (!any) begin
                        maxw <= wcnt;
                        minw <= wcnt;
                    end else begin
                        if (wcnt > maxw) maxw <= wcnt;
                        if (wcnt < minw) minw <= wcnt;
                    end
                end
            end
        end
    end
endmodule
