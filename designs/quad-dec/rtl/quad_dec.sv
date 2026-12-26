// quad_dec: 正交编码器接口 + 两相信号发生器，softreg shell 的 role 顶层（订单 20261226-92d4cf）。
// 寄存器表、总线协议：spec/architecture.md 第 6 节。读数据是读请求那个沿之前的值，reg_rvalid 在下一拍恰好一拍；
// 18 位地址全译码，未定义地址读 0、写无效果。忙（沿之前的 BUSY）时发生器配置寄存器、VEL_WIN 的写和 START 被忽略。
// 源选择是纯组合的二选一：CTRL.SRC=0 接 u_gen，=1 接 MANUAL 寄存器，送到 u_core 的 enc_a/enc_b/enc_z。
`timescale 1ns/1ps
module quad_dec (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h5155_4144_0000_0001;

    // ---- 寄存器
    logic             ctrl_src, ctrl_zclr;
    logic [7:0]       ctrl_filt;
    logic [2:0]       manual;           // {Z, B, A}
    logic [24:0]      vel_win;
    logic [31:0]      gen_steps;
    logic [15:0]      gen_per;
    logic             gen_gdir;
    logic [15:0]      gen_zn;
    logic [7:0]       gen_zw;
    logic [3:0][31:0] gl_g;
    logic [3:0][15:0] gl_o;
    logic [3:0][7:0]  gl_w;
    logic [3:0]       gl_ph;
    logic [3:0][31:0] il_k;
    logic [3:0]       il_en;

    logic busy, done;

    // reg_wdata[63:57] 没有寄存器用到
    /* verilator lint_off UNUSEDSIGNAL */
    logic unused_wdata;
    assign unused_wdata = ^reg_wdata[63:57];
    /* verilator lint_on UNUSEDSIGNAL */

    // ---- 写译码
    logic wr, cfg_ok;
    assign wr     = reg_write;
    assign cfg_ok = !busy;
    logic w_ctrl, w_manual, w_pos, w_err, w_idx, w_init, w_velwin, w_start;
    logic w_steps, w_per, w_cfg, w_phase, w_gl, w_il;
    assign w_ctrl   = wr && reg_addr == 18'd1;
    assign w_manual = wr && reg_addr == 18'd2;
    assign w_pos    = wr && reg_addr == 18'd4;
    assign w_err    = wr && reg_addr == 18'd6;
    assign w_idx    = wr && reg_addr == 18'd7;
    assign w_init   = wr && reg_addr == 18'd8;
    assign w_velwin = wr && reg_addr == 18'd9  && cfg_ok;
    assign w_start  = wr && reg_addr == 18'd16 && cfg_ok && reg_wdata[0];
    assign w_steps  = wr && reg_addr == 18'd17 && cfg_ok;
    assign w_per    = wr && reg_addr == 18'd18 && cfg_ok;
    assign w_cfg    = wr && reg_addr == 18'd19 && cfg_ok;
    assign w_phase  = wr && reg_addr == 18'd20 && cfg_ok;
    assign w_gl     = wr && reg_addr[17:2] == 16'd6 && cfg_ok;   // 24..27
    assign w_il     = wr && reg_addr[17:2] == 16'd7 && cfg_ok;   // 28..31

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            ctrl_src  <= 1'b0;
            ctrl_zclr <= 1'b0;
            ctrl_filt <= '0;
            manual    <= '0;
            vel_win   <= '0;
            gen_steps <= '0;
            gen_per   <= '0;
            gen_gdir  <= 1'b0;
            gen_zn    <= '0;
            gen_zw    <= '0;
            gl_g      <= '0;
            gl_o      <= '0;
            gl_w      <= '0;
            gl_ph     <= '0;
            il_k      <= '0;
            il_en     <= '0;
        end else begin
            if (w_ctrl) begin
                ctrl_src  <= reg_wdata[0];
                ctrl_zclr <= reg_wdata[1];
                ctrl_filt <= reg_wdata[15:8];
            end
            if (w_manual) manual    <= reg_wdata[2:0];
            if (w_velwin) vel_win   <= reg_wdata[24:0];
            if (w_steps)  gen_steps <= reg_wdata[31:0];
            if (w_per)    gen_per   <= reg_wdata[15:0];
            if (w_cfg) begin
                gen_gdir <= reg_wdata[0];
                gen_zn   <= reg_wdata[23:8];
                gen_zw   <= reg_wdata[31:24];
            end
            for (int i = 0; i < 4; i++) begin
                if (w_gl && reg_addr[1:0] == 2'(i)) begin
                    gl_g[i]  <= reg_wdata[31:0];
                    gl_o[i]  <= reg_wdata[47:32];
                    gl_w[i]  <= reg_wdata[55:48];
                    gl_ph[i] <= reg_wdata[56];
                end
                if (w_il && reg_addr[1:0] == 2'(i)) begin
                    il_k[i]  <= reg_wdata[31:0];
                    il_en[i] <= reg_wdata[32];
                end
            end
        end
    end

    // ---- 发生器
    logic        gen_a, gen_b, gen_z;
    logic [1:0]  gen_phase;
    logic [31:0] gen_step;
    quad_gen u_gen (
        .clk         (clk),
        .rst_n       (rst_n),
        .start       (w_start),
        .phase_wr    (w_phase),
        .phase_wdata (reg_wdata[1:0]),
        .cfg_steps   (gen_steps),
        .cfg_per     (gen_per),
        .cfg_gdir    (gen_gdir),
        .cfg_zn      (gen_zn),
        .cfg_zw      (gen_zw),
        .cfg_gl_g    (gl_g),
        .cfg_gl_o    (gl_o),
        .cfg_gl_w    (gl_w),
        .cfg_gl_ph   (gl_ph),
        .cfg_il_k    (il_k),
        .cfg_il_en   (il_en),
        .cfg_filt    (ctrl_filt),
        .gen_a       (gen_a),
        .gen_b       (gen_b),
        .gen_z       (gen_z),
        .busy        (busy),
        .done        (done),
        .phase       (gen_phase),
        .step_cnt    (gen_step)
    );

    // ---- 源选择（纯组合）
    logic src_a, src_b, src_z;
    assign src_a = ctrl_src ? manual[0] : gen_a;
    assign src_b = ctrl_src ? manual[1] : gen_b;
    assign src_z = ctrl_src ? manual[2] : gen_z;

    // ---- 解码核
    logic [31:0]        pos, err_cnt, idx_cnt;
    logic               dir, quiet;
    logic [2:0]         flt;            // {A, B, Z}
    logic signed [25:0] vel_last;
    logic [4:0]         vel_cnt;
    logic [15:0][25:0]  vel_buf;
    quad_dec_core u_core (
        .clk       (clk),
        .rst_n     (rst_n),
        .enc_a     (src_a),
        .enc_b     (src_b),
        .enc_z     (src_z),
        .cfg_filt  (ctrl_filt),
        .cfg_zclr  (ctrl_zclr),
        .init      (w_init),
        .init_pos  (reg_wdata[31:0]),
        .init_dir  (reg_wdata[32]),
        .pos_wr    (w_pos),
        .pos_wdata (reg_wdata[31:0]),
        .err_clr   (w_err),
        .idx_clr   (w_idx),
        .vel_win   (vel_win),
        .vel_clr   (w_velwin),
        .vel_start (w_start),
        .vel_rec   (busy),
        .pos       (pos),
        .dir       (dir),
        .err_cnt   (err_cnt),
        .idx_cnt   (idx_cnt),
        .flt       (flt),
        .quiet     (quiet),
        .vel_last  (vel_last),
        .vel_cnt   (vel_cnt),
        .vel_buf   (vel_buf)
    );

    // ---- 读：读请求那个沿之前的值
    logic [63:0] rd;
    always_comb begin
        rd = 64'd0;
        case (reg_addr)
            18'd0:  rd = ID_VALUE;
            18'd1:  rd = {48'd0, ctrl_filt, 6'd0, ctrl_zclr, ctrl_src};
            18'd2:  rd = {61'd0, manual};
            18'd3:  rd = {57'd0, flt[0], flt[1], flt[2], 1'b0, quiet, done, busy};
            18'd4:  rd = {{32{pos[31]}}, pos};
            18'd5:  rd = {63'd0, dir};
            18'd6:  rd = {32'd0, err_cnt};
            18'd7:  rd = {32'd0, idx_cnt};
            18'd9:  rd = {39'd0, vel_win};
            18'd10: rd = {59'd0, vel_cnt};
            18'd11: rd = {{38{vel_last[25]}}, vel_last};
            18'd17: rd = {32'd0, gen_steps};
            18'd18: rd = {48'd0, gen_per};
            18'd19: rd = {32'd0, gen_zw, gen_zn, 7'd0, gen_gdir};
            18'd20: rd = {62'd0, gen_phase};
            18'd21: rd = {32'd0, gen_step};
            default: begin
                if (reg_addr[17:2] == 16'd6)
                    rd = {7'd0, gl_ph[reg_addr[1:0]], gl_w[reg_addr[1:0]], gl_o[reg_addr[1:0]], gl_g[reg_addr[1:0]]};
                else if (reg_addr[17:2] == 16'd7)
                    rd = {31'd0, il_en[reg_addr[1:0]], il_k[reg_addr[1:0]]};
                else if (reg_addr[17:4] == 14'd2)
                    rd = {{38{vel_buf[reg_addr[3:0]][25]}}, vel_buf[reg_addr[3:0]]};
            end
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= '0;
        end else begin
            reg_rvalid <= reg_read;
            reg_rdata  <= reg_read ? rd : 64'd0;
        end
    end
endmodule
