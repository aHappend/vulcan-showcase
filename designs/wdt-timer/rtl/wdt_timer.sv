// wdt_timer: 定时器 + 看门狗，softreg shell 的 role（spec/architecture.md）
// 单时钟 clk，rst_n 低有效同步复位。读延迟 L=1；延时窗口 0x1000..0x1FFF 挂住 W=1000 拍后应答 0x3E8。
module wdt_timer (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    // ---------------- 常量 ----------------
    localparam logic [63:0] ID_VALUE   = 64'h5744_5454_494D_4552; // "WDTTIMER"
    localparam logic [63:0] VER_VALUE  = 64'h0000_0000_0000_0001;
    localparam logic [63:0] FEED_MAGIC = 64'h0000_0000_5AFE_C0DE;
    localparam int          W          = 1000;
    localparam logic [9:0]  W_M1       = 10'(W - 1);
    localparam logic [63:0] DELAY_DATA = 64'(W);

    localparam logic [17:0] A_ID          = 18'h00000;
    localparam logic [17:0] A_VERSION     = 18'h00001;
    localparam logic [17:0] A_TMR_CTRL    = 18'h00020;
    localparam logic [17:0] A_TMR_PSC     = 18'h00021;
    localparam logic [17:0] A_TMR_CMP0    = 18'h00022;
    localparam logic [17:0] A_TMR_CMP1    = 18'h00023;
    localparam logic [17:0] A_TMR_COUNT   = 18'h00024;
    localparam logic [17:0] A_TMR_FLAGS   = 18'h00025;
    localparam logic [17:0] A_WDT_CTRL    = 18'h00030;
    localparam logic [17:0] A_WDT_TIMEOUT = 18'h00031;
    localparam logic [17:0] A_WDT_FEED    = 18'h00032;
    localparam logic [17:0] A_WDT_COUNT   = 18'h00033;
    localparam logic [17:0] A_WDT_FLAGS   = 18'h00034;
    localparam logic [17:0] A_WDT_RESETS  = 18'h00035;

    // ---------------- 状态 ----------------
    // 定时器
    logic        t_run, t_os;
    logic [15:0] t_psc, t_pcnt;
    logic [31:0] t_cmp0, t_cmp1, t_cnt;
    logic        t_f0, t_f1;
    // 看门狗
    logic        w_en;
    logic [31:0] w_to, w_cnt, w_resets;
    logic        w_flag, w_bad, w_exp;
    // 延时读
    logic        d_pend;
    logic [9:0]  d_cnt;

    // ---------------- 写译码 ----------------
    wire wr_tctrl  = reg_write && (reg_addr == A_TMR_CTRL);
    wire wr_psc    = reg_write && (reg_addr == A_TMR_PSC);
    wire wr_cmp0   = reg_write && (reg_addr == A_TMR_CMP0);
    wire wr_cmp1   = reg_write && (reg_addr == A_TMR_CMP1);
    wire wr_tflags = reg_write && (reg_addr == A_TMR_FLAGS);
    wire wr_wctrl  = reg_write && (reg_addr == A_WDT_CTRL);
    wire wr_wto    = reg_write && (reg_addr == A_WDT_TIMEOUT);
    wire wr_feed   = reg_write && (reg_addr == A_WDT_FEED);
    wire wr_wflags = reg_write && (reg_addr == A_WDT_FLAGS);
    wire wr_resets = reg_write && (reg_addr == A_WDT_RESETS);

    wire wd_run = reg_wdata[0];
    wire wd_os  = reg_wdata[1];

    // ---------------- 定时器下一状态（T1..T7） ----------------
    logic        t_run_n, t_os_n;
    logic [15:0] t_pcnt_n;
    logic [31:0] t_cnt_n;
    logic        t_take;      // 本沿有一次“取值”
    logic [31:0] t_take_v;    // 取到的值
    logic [31:0] t_cnt_p1;

    assign t_cnt_p1 = t_cnt + 32'd1;

    always_comb begin
        t_run_n  = t_run;
        t_os_n   = t_os;
        t_pcnt_n = t_pcnt;
        t_cnt_n  = t_cnt;
        t_take   = 1'b0;
        t_take_v = 32'd0;
        if (wr_tctrl && !wd_run) begin
            // T1 停止写
            t_run_n = 1'b0;
            t_os_n  = wd_os;
        end else if (wr_tctrl && !t_run) begin
            // T2 启动写（wd_run=1 且原来不运行）
            t_cnt_n  = 32'd0;
            t_pcnt_n = 16'd0;
            t_run_n  = !(wd_os && (t_cmp1 == 32'd0));
            t_os_n   = wd_os;
            t_take   = 1'b1;
            t_take_v = 32'd0;
        end else begin
            // T4 推进（T3：运行中写 RUN=1 也走这里，用旧 ONESHOT）
            if (t_run) begin
                if (t_pcnt < t_psc) begin
                    t_pcnt_n = t_pcnt + 16'd1;
                end else begin
                    t_pcnt_n = 16'd0;
                    if (t_cnt >= t_cmp1) begin
                        if (!t_os) begin
                            t_cnt_n  = 32'd0;
                            t_take   = 1'b1;
                            t_take_v = 32'd0;
                        end else begin
                            t_run_n = 1'b0;
                        end
                    end else begin
                        t_cnt_n  = t_cnt_p1;
                        t_take   = 1'b1;
                        t_take_v = t_cnt_p1;
                        if (t_os && (t_cnt_p1 == t_cmp1))
                            t_run_n = 1'b0;
                    end
                end
            end
            // T3：ONESHOT 取写入值；RUN 保持（或由自动停止清 0，自动停止优先）
            if (wr_tctrl)
                t_os_n = wd_os;
        end
    end

    wire t_set0 = t_take && (t_take_v == t_cmp0);
    wire t_set1 = t_take && (t_take_v == t_cmp1);

    // ---------------- 看门狗下一状态（W1..W9） ----------------
    logic        w_en_n;
    logic [31:0] w_cnt_n;
    logic        w_ev, w_set_bad, w_set_exp;
    logic        w_full;  // X.wcount+1 >= X.T，33 位无符号

    assign w_full = ({1'b0, w_cnt} + 33'd1) >= {1'b0, w_to};

    always_comb begin
        w_en_n    = w_en;
        w_cnt_n   = w_cnt;
        w_ev      = 1'b0;
        w_set_bad = 1'b0;
        w_set_exp = 1'b0;
        if (wr_wctrl && wd_run && !w_en) begin
            // W1 使能写
            w_en_n  = 1'b1;
            w_cnt_n = 32'd0;
        end else if (wr_wctrl && !wd_run) begin
            // W2 关闭写
            w_en_n = 1'b0;
        end else if (w_en) begin
            // W5 计时（W3 运行中写 EN=1 也走这里）
            if (wr_feed && (reg_wdata == FEED_MAGIC)) begin
                w_cnt_n = 32'd0;
            end else if (wr_feed) begin
                w_ev      = 1'b1;
                w_cnt_n   = 32'd0;
                w_set_bad = 1'b1;
                w_set_exp = w_full;
            end else if (w_full) begin
                w_ev      = 1'b1;
                w_cnt_n   = 32'd0;
                w_set_exp = 1'b1;
            end else begin
                w_cnt_n = w_cnt + 32'd1;
            end
        end
        // W4：未使能时 wcount 保持，喂狗忽略（默认值即是）
    end

    // ---------------- 读多路器（X[T-1] 的值） ----------------
    logic [63:0] rd_mux;
    always_comb begin
        unique case (reg_addr)
            A_ID:          rd_mux = ID_VALUE;
            A_VERSION:     rd_mux = VER_VALUE;
            A_TMR_CTRL:    rd_mux = {62'd0, t_os, t_run};
            A_TMR_PSC:     rd_mux = {48'd0, t_psc};
            A_TMR_CMP0:    rd_mux = {32'd0, t_cmp0};
            A_TMR_CMP1:    rd_mux = {32'd0, t_cmp1};
            A_TMR_COUNT:   rd_mux = {32'd0, t_cnt};
            A_TMR_FLAGS:   rd_mux = {62'd0, t_f1, t_f0};
            A_WDT_CTRL:    rd_mux = {63'd0, w_en};
            A_WDT_TIMEOUT: rd_mux = {32'd0, w_to};
            A_WDT_COUNT:   rd_mux = {32'd0, w_cnt};
            A_WDT_FLAGS:   rd_mux = {61'd0, w_exp, w_bad, w_flag};
            A_WDT_RESETS:  rd_mux = {32'd0, w_resets};
            default:       rd_mux = 64'd0;   // 未定义索引与 WDT_FEED 读 0
        endcase
    end

    wire in_delay = (reg_addr[17:12] == 6'h01);
    wire rd_take  = reg_read && !d_pend;          // R4：挂起期间的读忽略

    // ---------------- 时序 ----------------
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            t_run      <= 1'b0;
            t_os       <= 1'b0;
            t_psc      <= 16'd0;
            t_pcnt     <= 16'd0;
            t_cmp0     <= 32'd0;
            t_cmp1     <= 32'hFFFF_FFFF;
            t_cnt      <= 32'd0;
            t_f0       <= 1'b0;
            t_f1       <= 1'b0;
            w_en       <= 1'b0;
            w_to       <= 32'hFFFF_FFFF;
            w_cnt      <= 32'd0;
            w_resets   <= 32'd0;
            w_flag     <= 1'b0;
            w_bad      <= 1'b0;
            w_exp      <= 1'b0;
            d_pend     <= 1'b0;
            d_cnt      <= 10'd0;
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            // 定时器
            t_run  <= t_run_n;
            t_os   <= t_os_n;
            t_pcnt <= t_pcnt_n;
            t_cnt  <= t_cnt_n;
            if (wr_psc)  t_psc  <= reg_wdata[15:0];
            if (wr_cmp0) t_cmp0 <= reg_wdata[31:0];
            if (wr_cmp1) t_cmp1 <= reg_wdata[31:0];
            // T6：写 1 清零，置位优先
            t_f0 <= (t_f0 & ~(wr_tflags & reg_wdata[0])) | t_set0;
            t_f1 <= (t_f1 & ~(wr_tflags & reg_wdata[1])) | t_set1;

            // 看门狗
            w_en  <= w_en_n;
            w_cnt <= w_cnt_n;
            if (wr_wto) w_to <= reg_wdata[31:0];
            // W7：写 1 清零，置位优先
            w_flag <= (w_flag & ~(wr_wflags & reg_wdata[0])) | w_ev;
            w_bad  <= (w_bad  & ~(wr_wflags & reg_wdata[1])) | w_set_bad;
            w_exp  <= (w_exp  & ~(wr_wflags & reg_wdata[2])) | w_set_exp;
            // W6/W8：复位次数
            if (wr_resets)
                w_resets <= {31'd0, w_ev};
            else if (w_ev)
                w_resets <= w_resets + 32'd1;

            // 读通道（R2..R5）
            reg_rvalid <= 1'b0;
            if (d_pend) begin
                if (d_cnt == 10'd0) begin
                    d_pend     <= 1'b0;
                    reg_rvalid <= 1'b1;
                    reg_rdata  <= DELAY_DATA;
                end else begin
                    d_cnt <= d_cnt - 10'd1;
                end
            end else if (rd_take) begin
                if (in_delay) begin
                    d_pend <= 1'b1;
                    d_cnt  <= W_M1;   // 沿 T+k 看到 W-k，k=W 时应答
                end else begin
                    reg_rvalid <= 1'b1;
                    reg_rdata  <= rd_mux;
                end
            end
        end
    end
endmodule
