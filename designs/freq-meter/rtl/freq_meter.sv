// freq_meter: softreg shell 上的频率计 role（顶层）
// 结构（spec/architecture.md 第 2 节）：
//   u_src   (fm_src)   信号源：锁存的 N-1/H/H2 -> sig
//   u_gate  (fm_gate)  闸门：锁存的 P/G -> gate, fin
//   u_meter (fm_meter) 频率计：只看 sig、gate 和重启脉冲
//   本模块：寄存器块、范围检查、启动规则 A/B/C、STATUS、结果寄存器、读通路与 WAIT 窗口。
// 时序约定见 notes/design.md：读延迟 L=1，第 0 拍 = 沿 W+1 之后，完成沿 E = W+P+G+2（C=2）。
module freq_meter (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    // ---------------------------------------------------------------- 寄存器索引
    localparam logic [17:0] A_ID      = 18'h00000;
    localparam logic [17:0] A_CFG_N   = 18'h00020;
    localparam logic [17:0] A_CFG_H   = 18'h00021;
    localparam logic [17:0] A_CFG_H2  = 18'h00022;
    localparam logic [17:0] A_CFG_P   = 18'h00023;
    localparam logic [17:0] A_CFG_G   = 18'h00024;
    localparam logic [17:0] A_START   = 18'h00028;
    localparam logic [17:0] A_STATUS  = 18'h00029;
    localparam logic [17:0] A_COUNT   = 18'h0002A;
    localparam logic [17:0] A_MAX_W   = 18'h0002B;
    localparam logic [17:0] A_MIN_W   = 18'h0002C;
    localparam logic [17:0] A_NUM_ACC = 18'h00030;
    localparam logic [17:0] A_NUM_REJ = 18'h00031;
    localparam logic [17:0] A_NUM_DON = 18'h00032;
    localparam logic [63:0] ID_VALUE  = 64'h4652_4551_4D54_5231; // "FREQMTR1"
    localparam logic [9:0]  WAIT_LAST = 10'd999;                  // 挂满 1000 拍

    // ---------------------------------------------------------------- 配置寄存器（完整 64 位）
    logic [63:0] cfg_n, cfg_h, cfg_h2, cfg_p, cfg_g;

    // ---------------------------------------------------------------- 状态与结果
    logic        busy, done, err, nopulse;
    logic [23:0] res_count;
    logic [19:0] res_maxw, res_minw;
    logic [31:0] num_acc, num_rej, num_done;

    // ---------------------------------------------------------------- 三个功能块
    // src 和 gate 在接受启动的沿 W 各自从配置寄存器锁存自己的参数（合法配置的低位足够）。
    // meter 不接任何配置。
    logic        sig, gate, fin;
    logic [23:0] m_cnt;
    logic [19:0] m_maxw, m_minw;
    logic        m_any;
    logic        accept;

    fm_src u_src (
        .clk(clk), .rst_n(rst_n), .restart(accept),
        .cfg_n(cfg_n[19:0]), .cfg_h(cfg_h[19:0]), .cfg_h2(cfg_h2[19:0]), .sig(sig)
    );

    fm_gate u_gate (
        .clk(clk), .rst_n(rst_n), .restart(accept),
        .p(cfg_p[19:0]), .g(cfg_g[24:0]), .gate(gate), .fin(fin)
    );

    fm_meter u_meter (
        .clk(clk), .rst_n(rst_n), .restart(accept),
        .sig(sig), .gate(gate),
        .cnt(m_cnt), .maxw(m_maxw), .minw(m_minw), .any(m_any)
    );

    // ---------------------------------------------------------------- 范围检查（组合，用沿 W 之前的配置值）
    // 按完整 64 位无符号比较。N 合法时 N < 2^21，所以 X < N 等价于 X[63:21]==0 且 X[20:0] < N[20:0]。
    logic n_ok, h_ok, h2_ok, p_ok, g_ok, cfg_legal;
    always_comb begin
        n_ok  = (cfg_n[63:21] == '0) && (cfg_n[20:0] >= 21'd2) && (cfg_n[20:0] <= 21'h100000);
        h_ok  = (cfg_h[63:21] == '0) && (cfg_h[20:0] != '0) && (cfg_h[20:0] < cfg_n[20:0]);
        h2_ok = (cfg_h2[63:21] == '0) && (cfg_h2[20:0] != '0) && (cfg_h2[20:0] < cfg_n[20:0]);
        p_ok  = (cfg_p[63:21] == '0) && (cfg_p[20:0] < cfg_n[20:0]);
        g_ok  = (cfg_g[63:25] == '0) && (cfg_g[24:0] != '0) && (cfg_g[24:0] <= 25'h1000000);
        cfg_legal = n_ok && h_ok && h2_ok && p_ok && g_ok;
    end

    // ---------------------------------------------------------------- 启动规则 A / B / C
    logic start_req, reject;
    assign start_req = reg_write && (reg_addr == A_START) && reg_wdata[0];
    assign accept    = start_req && !busy &&  cfg_legal;   // C
    assign reject    = start_req && !busy && !cfg_legal;   // B
    // A: start_req && busy -> 什么也不做

    // BUSY 在本沿之后的值（WAIT 应答用）
    logic busy_next;
    assign busy_next = accept ? 1'b1 : (fin ? 1'b0 : busy);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cfg_n <= '0; cfg_h <= '0; cfg_h2 <= '0; cfg_p <= '0; cfg_g <= '0;
        end else if (reg_write) begin
            case (reg_addr)
                A_CFG_N:  cfg_n  <= reg_wdata;
                A_CFG_H:  cfg_h  <= reg_wdata;
                A_CFG_H2: cfg_h2 <= reg_wdata;
                A_CFG_P:  cfg_p  <= reg_wdata;
                A_CFG_G:  cfg_g  <= reg_wdata;
                default: ;
            endcase
        end
    end

    // STATUS、结果寄存器、计数器。accept 与 fin 不会同沿（fin 时 BUSY=1，启动被忽略）。
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            busy <= 1'b0; done <= 1'b0; err <= 1'b0; nopulse <= 1'b0;
            res_count <= '0; res_maxw <= '0; res_minw <= '0;
            num_acc <= '0; num_rej <= '0; num_done <= '0;
        end else if (accept) begin
            busy <= 1'b1; done <= 1'b0; err <= 1'b0; nopulse <= 1'b0;
            res_count <= '0; res_maxw <= '0; res_minw <= '0;
            num_acc <= num_acc + 32'd1;
        end else if (reject) begin
            err <= 1'b1;
            num_rej <= num_rej + 32'd1;
        end else if (fin) begin
            busy <= 1'b0; done <= 1'b1;
            nopulse   <= ~m_any;
            res_count <= m_cnt;
            res_maxw  <= m_maxw;
            res_minw  <= m_minw;
            num_done  <= num_done + 32'd1;
        end
    end

    // ---------------------------------------------------------------- 读通路（L=1）与 WAIT 窗口
    logic        is_wait;
    logic        pend;
    logic [9:0]  wcnt;
    logic [63:0] rd_mux;
    assign is_wait = (reg_addr[17:15] == 3'b001);   // 0x08000 .. 0x0FFFF

    always_comb begin
        case (reg_addr)
            A_ID:      rd_mux = ID_VALUE;
            A_CFG_N:   rd_mux = cfg_n;
            A_CFG_H:   rd_mux = cfg_h;
            A_CFG_H2:  rd_mux = cfg_h2;
            A_CFG_P:   rd_mux = cfg_p;
            A_CFG_G:   rd_mux = cfg_g;
            A_STATUS:  rd_mux = {60'd0, nopulse, err, done, busy};
            A_COUNT:   rd_mux = {40'd0, res_count};
            A_MAX_W:   rd_mux = {44'd0, res_maxw};
            A_MIN_W:   rd_mux = {44'd0, res_minw};
            A_NUM_ACC: rd_mux = {32'd0, num_acc};
            A_NUM_REJ: rd_mux = {32'd0, num_rej};
            A_NUM_DON: rd_mux = {32'd0, num_done};
            default:   rd_mux = 64'd0;   // 未映射、START、WAIT 窗口
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= '0;
            pend       <= 1'b0;
            wcnt       <= '0;
        end else begin
            reg_rvalid <= 1'b0;
            if (pend) begin
                // 挂起中的 WAIT 读：BUSY 在本沿之后为 0，或已挂到沿 R+999，则本沿置 rvalid（沿 R+k / R+1000 被采样）
                // 挂起期间来的读被忽略
                if (!busy_next || wcnt == WAIT_LAST) begin
                    reg_rvalid <= 1'b1;
                    reg_rdata  <= 64'd0;
                    pend       <= 1'b0;
                end else begin
                    wcnt <= wcnt + 10'd1;
                end
            end else if (reg_read) begin
                if (is_wait) begin
                    if (!busy_next) begin
                        reg_rvalid <= 1'b1;
                        reg_rdata  <= 64'd0;
                    end else begin
                        pend <= 1'b1;
                        wcnt <= 10'd1;
                    end
                end else begin
                    reg_rvalid <= 1'b1;
                    reg_rdata  <= rd_mux;
                end
            end
        end
    end
endmodule
