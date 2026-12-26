// quad_dec_core: 正交编码器解码核（订单 20261226-92d4cf，spec/architecture.md 第 3、5 节）。
//
// 以 IP 库 vulcan 的 vulcan_quadrature_decoder（ip:vulcan/ip/quadrature_decoder/rtl/vulcan_quadrature_decoder.sv）
// 为基础改写（改过的 IP 文件）：
//   - 去掉 cfg_max：位置是 32 位补码回绕；去掉 cfg_zq/cfg_zab：索引就是滤波后 Z 的上升沿；
//   - 复位低有效 rst_n，同步级 s1/s2 也复位为 0，滤波后电平 f 复位为 0（IP 取 s2），dir 复位为 1（正转）；
//   - INIT：该沿把 s1/s2/f 对齐到当前输入，fc 清 0，预置 pos/dir，清错误计数和索引计数，本沿无事件；
//   - POS 写优先于索引清零，索引清零优先于合法步；
//   - 加错误计数 err_cnt、索引计数 idx_cnt（各 32 位，回绕，写清 0）；
//   - 测速按第 5 节重做：START 对齐，被接受的 VEL_WIN 写清 wc/net，16 个完整窗口的缓冲和实时 VEL_LAST。
// 所有输出都是寄存器，quiet 除外（组合量：输入、s1、s2、f 三路都相等）。
`timescale 1ns/1ps
module quad_dec_core (
    input  logic               clk,
    input  logic               rst_n,
    input  logic               enc_a,
    input  logic               enc_b,
    input  logic               enc_z,
    input  logic [7:0]         cfg_filt,   // FILT：新电平要连续 FILT+1 个沿才被采纳
    input  logic               cfg_zclr,   // 1：索引事件清零位置
    input  logic               init,       // INIT 写（该沿）
    input  logic [31:0]        init_pos,
    input  logic               init_dir,
    input  logic               pos_wr,     // POS 写（该沿）
    input  logic [31:0]        pos_wdata,
    input  logic               err_clr,    // ERR_CNT 写（该沿）
    input  logic               idx_clr,    // IDX_CNT 写（该沿）
    input  logic [24:0]        vel_win,    // 窗口拍数，0 关闭
    input  logic               vel_clr,    // 被接受的 VEL_WIN 写（该沿）
    input  logic               vel_start,  // 被接受的 START（该沿）
    input  logic               vel_rec,    // 沿之前发生器忙：关闭的窗口写进缓冲
    output logic [31:0]        pos,
    output logic               dir,
    output logic [31:0]        err_cnt,
    output logic [31:0]        idx_cnt,
    output logic [2:0]         flt,        // 滤波后电平 {A, B, Z}
    output logic               quiet,
    output logic signed [25:0] vel_last,
    output logic [4:0]         vel_cnt,
    output logic [15:0][25:0]  vel_buf
);
    // ---- 同步与滤波：位 2 = A，1 = B，0 = Z
    logic [2:0] src;
    assign src = {enc_a, enc_b, enc_z};
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic [2:0] s1;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic [2:0] s2;
    logic [2:0] f, fn;
    logic [2:0][7:0] fc;

    always_comb
        for (int i = 0; i < 3; i++) fn[i] = (s2[i] != f[i] && fc[i] >= cfg_filt) ? s2[i] : f[i];

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s1 <= '0;
            s2 <= '0;
            f  <= '0;
            fc <= '0;
        end else if (init) begin
            s1 <= src;
            s2 <= src;
            f  <= src;
            fc <= '0;
        end else begin
            s1 <= src;
            s2 <= s1;
            f  <= fn;
            for (int i = 0; i < 3; i++)
                fc[i] <= (s2[i] == f[i] || fc[i] >= cfg_filt) ? 8'd0 : fc[i] + 8'd1;
        end
    end

    assign flt   = f;
    assign quiet = (src == s1) && (s1 == s2) && (s2 == f);

    // ---- 解码事件（INIT 沿上没有事件）
    logic cnt, bad, up, zev;
    assign cnt = !init && ((fn[2] ^ f[2]) ^ (fn[1] ^ f[1]));   // 恰好一相变化：合法步
    assign bad = !init && (fn[2] != f[2]) && (fn[1] != f[1]);  // 两相同沿都变：非法跳变
    assign up  = fn[2] ^ f[1];                                 // 格雷序 00->10->11->01 为正转
    assign zev = !init && !f[0] && fn[0];                      // 滤波后 Z 的上升沿

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            pos     <= '0;
            dir     <= 1'b1;
            err_cnt <= '0;
            idx_cnt <= '0;
        end else if (init) begin
            pos     <= init_pos;
            dir     <= init_dir;
            err_cnt <= '0;
            idx_cnt <= '0;
        end else begin
            if (pos_wr)              pos <= pos_wdata;
            else if (zev && cfg_zclr) pos <= '0;
            else if (cnt)            pos <= up ? pos + 32'd1 : pos - 32'd1;
            if (cnt) dir <= up;
            if (err_clr)  err_cnt <= '0;
            else if (bad) err_cnt <= err_cnt + 32'd1;
            if (idx_clr)  idx_cnt <= '0;
            else if (zev) idx_cnt <= idx_cnt + 32'd1;
        end
    end

    // ---- 测速（第 5 节）
    logic [24:0]        wc;
    logic signed [25:0] net, nd;
    logic               close, buf_we;
    assign nd     = !cnt ? net : up ? net + 26'sd1 : net - 26'sd1;
    assign close  = !vel_start && !vel_clr && vel_win != 25'd0 && wc == vel_win - 25'd1;
    assign buf_we = close && vel_rec && !vel_cnt[4];

    always_ff @(posedge clk) begin
        if (!rst_n || vel_start) begin
            wc       <= '0;
            net      <= '0;
            vel_last <= '0;
            vel_cnt  <= '0;
        end else if (vel_clr || vel_win == 25'd0) begin
            wc  <= '0;
            net <= '0;
        end else if (close) begin
            wc       <= '0;
            net      <= '0;
            vel_last <= nd;
            if (buf_we) vel_cnt <= vel_cnt + 5'd1;
        end else begin
            wc  <= wc + 25'd1;
            net <= nd;
        end
    end

    logic signed [25:0] vb [16];
    genvar k;
    generate
        for (k = 0; k < 16; k++) begin : g_buf
            always_ff @(posedge clk) begin
                if (!rst_n || vel_start) vb[k] <= '0;
                else if (buf_we && vel_cnt[3:0] == 4'(k)) vb[k] <= nd;
            end
            assign vel_buf[k] = vb[k];
        end
    endgenerate
endmodule
