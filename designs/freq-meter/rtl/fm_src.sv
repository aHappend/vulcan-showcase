// fm_src: 信号源 src（spec/architecture.md 第 2 节第 1 块）
// 在重启沿 W 从配置寄存器（沿 W 之前的值，已通过范围检查）锁存 N-1、H、H2，
// 输出一位方波 sig（寄存器输出）。
// 重启在沿 W：sig <= 0（重启前一拍按低电平算），相位 ph <= 0，奇偶位 odd <= 0。
// 之后每个沿输出一拍：沿 W+1+t 之后 sig = 第 t 拍的值，
//   第 t 拍在周期 k = t/N 的相位 ph = t mod N，sig = ph < (k 奇 ? H2 : H)。
module fm_src (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        restart,   // 被接受的启动（沿 W 一拍）
    input  logic [19:0] cfg_n,     // CFG_N[19:0]（N=2^20 时为 0，N-1 回绕成 0xFFFFF）
    input  logic [19:0] cfg_h,     // CFG_H[19:0]
    input  logic [19:0] cfg_h2,    // CFG_H2[19:0]
    output logic        sig
);
    logic [19:0] nm1, h, h2;   // 锁存的 N-1、H、H2
    logic [19:0] ph;           // 下一拍要输出的那一拍在周期内的相位 0..N-1
    logic        odd;          // 下一拍要输出的那一拍所在周期的奇偶

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            nm1 <= '0;
            h   <= '0;
            h2  <= '0;
            ph  <= '0;
            odd <= 1'b0;
            sig <= 1'b0;
        end else if (restart) begin
            nm1 <= cfg_n - 20'd1;
            h   <= cfg_h;
            h2  <= cfg_h2;
            ph  <= '0;
            odd <= 1'b0;
            sig <= 1'b0;
        end else begin
            sig <= (ph < (odd ? h2 : h));
            if (ph == nm1) begin
                ph  <= '0;
                odd <= ~odd;
            end else begin
                ph  <= ph + 20'd1;
            end
        end
    end
endmodule
