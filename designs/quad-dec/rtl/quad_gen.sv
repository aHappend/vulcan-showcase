// quad_gen: 可编程两相信号发生器（订单 20261226-92d4cf，spec/architecture.md 第 4 节）。
//
// 配置由顶层的寄存器给出（忙时顶层不让写，所以运行中配置不变）；相位 p 在本模块里。
// 启动沿 s：busy=1，done=0，步计数 j、步内计数 cyc、Z 步计数 zs、Z 脉冲计数、毛刺计数全部清 0；p 保持原值。
// 第 j 步的跳变在沿 s+(j+1)*P（P = max(PER,1)）：正常步 p±1，命中使能的非法槽 p+2。
// Z：第 j 步跳变沿 T 上若 (j+1) 是 ZN 的倍数（ZN、ZW 都非 0），Z 在沿 T .. T+ZW-1 之后为 1，重叠时重新计满。
// 毛刺槽 g（Wg≠0 且 G<STEPS）：在 j 变为 G 的沿（G=0 时即沿 s）装载偏移计数 O，再过 O+1 个沿起反相 Wg 个沿，
//   即沿 s+a .. s+a+Wg-1 之后反相，a = G*P + O + 1。
// 结束：pending（还有步、毛刺待发或在作用、Z 在作用）第一次在沿 s+E 之后为 0；沿 s+E+1 起尾段计数 tc<=0，
//   之后每沿 tc >= FILT+4 则 done=1、busy=0，否则 tc+1。完成沿 D = s+E+FILT+6。
// 输出组合：gen_a/gen_b = GRAY[p] 异或该相的毛刺，gen_z = Z 脉冲计数非 0；只取决于沿后的状态。
`timescale 1ns/1ps
module quad_gen (
    input  logic             clk,
    input  logic             rst_n,
    input  logic             start,        // 被接受的 START（沿之前不忙）
    input  logic             phase_wr,     // 被接受的 GEN_PHASE 写
    input  logic [1:0]       phase_wdata,
    input  logic [31:0]      cfg_steps,
    input  logic [15:0]      cfg_per,
    input  logic             cfg_gdir,     // 0 正转（p+1），1 反转（p-1）
    input  logic [15:0]      cfg_zn,
    input  logic [7:0]       cfg_zw,
    input  logic [3:0][31:0] cfg_gl_g,     // 毛刺步号
    input  logic [3:0][15:0] cfg_gl_o,     // 毛刺起始偏移
    input  logic [3:0][7:0]  cfg_gl_w,     // 毛刺宽度（0 关闭）
    input  logic [3:0]       cfg_gl_ph,    // 毛刺相别（0 A，1 B）
    input  logic [3:0][31:0] cfg_il_k,     // 非法跳变步号
    input  logic [3:0]       cfg_il_en,    // 非法跳变使能
    input  logic [7:0]       cfg_filt,     // 尾段长度取 FILT（沿之前的值）
    output logic             gen_a,
    output logic             gen_b,
    output logic             gen_z,
    output logic             busy,
    output logic             done,
    output logic [1:0]       phase,
    output logic [31:0]      step_cnt      // GEN_STEP：本次运行已完成的步数
);
    logic [1:0]       p;
    logic [31:0]      j;
    logic [15:0]      cyc, zs;
    logic [7:0]       zc;
    logic [3:0]       armed;
    logic [3:0][15:0] oc;
    logic [3:0][7:0]  gw;
    logic             tail;
    logic [8:0]       tc;

    logic [15:0] pm1;
    logic [31:0] jn;
    logic        more, xfer, ill, zfire, pending;
    logic [3:0]  gvalid, gact;
    assign pm1  = (cfg_per == 16'd0) ? 16'd0 : cfg_per - 16'd1;
    assign jn   = j + 32'd1;
    assign more = (j != cfg_steps);                     // 还有步没走
    assign xfer = busy && !tail && more && cyc == pm1;  // 本沿是一步的跳变沿
    always_comb begin
        ill = 1'b0;
        for (int i = 0; i < 4; i++) begin
            if (cfg_il_en[i] && cfg_il_k[i] == j) ill = 1'b1;
            gvalid[i] = cfg_gl_w[i] != 8'd0 && cfg_gl_g[i] < cfg_steps;
            gact[i]   = gw[i] != 8'd0;
        end
    end
    assign zfire   = xfer && cfg_zn != 16'd0 && cfg_zw != 8'd0 && zs == cfg_zn - 16'd1;
    assign pending = more || (|armed) || (|gact) || zc != 8'd0;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            p     <= 2'd0;
            busy  <= 1'b0;
            done  <= 1'b0;
            tail  <= 1'b0;
            tc    <= '0;
            j     <= '0;
            cyc   <= '0;
            zs    <= '0;
            zc    <= '0;
            armed <= '0;
            oc    <= '0;
            gw    <= '0;
        end else if (start) begin
            busy <= 1'b1;
            done <= 1'b0;
            tail <= 1'b0;
            tc   <= '0;
            j    <= '0;
            cyc  <= '0;
            zs   <= '0;
            zc   <= '0;
            gw   <= '0;
            for (int i = 0; i < 4; i++) begin
                armed[i] <= gvalid[i] && cfg_gl_g[i] == 32'd0;
                oc[i]    <= cfg_gl_o[i];
            end
        end else begin
            if (phase_wr) p <= phase_wdata;
            if (busy && !tail) begin
                // 步
                if (more) begin
                    if (cyc == pm1) begin
                        cyc <= '0;
                        j   <= jn;
                        p   <= ill ? p + 2'd2 : cfg_gdir ? p - 2'd1 : p + 2'd1;
                        if (cfg_zn != 16'd0) zs <= (zs == cfg_zn - 16'd1) ? 16'd0 : zs + 16'd1;
                    end else begin
                        cyc <= cyc + 16'd1;
                    end
                end
                // Z 脉冲
                if (zfire)             zc <= cfg_zw;
                else if (zc != 8'd0)   zc <= zc - 8'd1;
                // 毛刺
                for (int i = 0; i < 4; i++) begin
                    if (armed[i]) begin
                        if (oc[i] == 16'd0) begin
                            armed[i] <= 1'b0;
                            gw[i]    <= cfg_gl_w[i];
                        end else begin
                            oc[i] <= oc[i] - 16'd1;
                        end
                    end else if (gact[i]) begin
                        gw[i] <= gw[i] - 8'd1;
                    end
                    if (xfer && gvalid[i] && cfg_gl_g[i] == jn) begin
                        armed[i] <= 1'b1;
                        oc[i]    <= cfg_gl_o[i];
                    end
                end
                // 沿之前已无待变的输出：进入尾段
                if (!pending) begin
                    tail <= 1'b1;
                    tc   <= '0;
                end
            end else if (busy && tail) begin
                if (tc >= {1'b0, cfg_filt} + 9'd4) begin
                    done <= 1'b1;
                    busy <= 1'b0;
                    tail <= 1'b0;
                end else begin
                    tc <= tc + 9'd1;
                end
            end
        end
    end

    logic gla, glb;
    always_comb begin
        gla = 1'b0;
        glb = 1'b0;
        for (int i = 0; i < 4; i++) begin
            if (gact[i] && !cfg_gl_ph[i]) gla = 1'b1;
            if (gact[i] &&  cfg_gl_ph[i]) glb = 1'b1;
        end
    end
    // GRAY = [00, 10, 11, 01]（{A,B}）：A = p[1]^p[0]，B = p[1]
    assign gen_a    = (p[1] ^ p[0]) ^ gla;
    assign gen_b    = p[1] ^ glb;
    assign gen_z    = zc != 8'd0;
    assign phase    = p;
    assign step_cnt = j;
endmodule
