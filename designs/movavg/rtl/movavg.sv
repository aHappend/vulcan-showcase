// movavg: 16 位有符号滑动平均滤波器，softreg shell 的 role（订单 20261226-4e85fc）。
// 依据 spec/architecture.md。微架构与拍数见 notes/design.md。
//   读应答：采样沿之后第 2 拍（固定，所有寄存器相同）。
//   样本输出：接受沿之后第 19 个沿进入输出缓冲（DONE）。
module movavg (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h4D41_5647_0000_0001;
    localparam int          DIV_STAGES = 17;   // 商 ≤ 32768 < 2^17

    // ------------------------------------------------------------------
    // 访问译码（rst_n 为低时一切访问都忽略）
    // ------------------------------------------------------------------
    logic rd_en, wr_en;
    assign rd_en = reg_read  & rst_n;
    assign wr_en = reg_write & rst_n;

    logic wr_ctrl, wr_n, wr_sample, rd_out;
    assign wr_ctrl   = wr_en & (reg_addr == 18'd1);
    assign wr_n      = wr_en & (reg_addr == 18'd2);
    assign wr_sample = wr_en & (reg_addr == 18'd3);
    assign rd_out    = rd_en & (reg_addr == 18'd4);

    // ------------------------------------------------------------------
    // 状态寄存器
    // ------------------------------------------------------------------
    logic [8:0]  n_q;          // 窗口长度 1..256
    logic [10:0] ready_q;      // 已算好可弹出 0..1024
    logic [10:0] occ_q;        // 占用槽数 0..1024
    logic [8:0]  hist_q;       // 已有样本数 0..256（饱和）
    logic [15:0] cnt_q;        // 清空以来接受的样本数，模 65536（= 下一个样本的 SEQ）
    logic [24:0] plast_q;      // P_cnt：清空以来全部样本之和，模 2^25
    logic        ovf_q, nerr_q;
    logic [31:0] drop_q;
    logic [63:0] accepted_q, popped_q;
    logic [9:0]  wr_ptr_q, rd_ptr_q;

    // 本沿的事件
    logic clear_hist, clear_flags, accept, drop, pop, done;
    logic n_valid;
    assign clear_hist  = wr_ctrl & reg_wdata[0];
    assign clear_flags = wr_ctrl & reg_wdata[1];
    assign accept      = wr_sample & ~occ_q[10];           // 沿之前 OCC < 1024
    assign drop        = wr_sample &  occ_q[10];           // 沿之前 OCC == 1024
    assign pop         = rd_out & (ready_q != 11'd0);      // 沿之前 READY > 0
    assign n_valid     = (reg_wdata[63:9] == 55'd0) && (reg_wdata[8:0] != 9'd0) && (reg_wdata[8:0] <= 9'd256);

    // ------------------------------------------------------------------
    // 接受一个样本时的量（全部用沿之前的状态）
    // ------------------------------------------------------------------
    logic signed [15:0] x;
    logic [24:0] pc;           // P_c = P_(c-1) + x
    logic [8:0]  hist_new;     // min(hist+1, 256)
    logic [8:0]  n_eff;        // n = min(N, c)
    logic        p0_zero;      // n == c：P_(c-n) = P_0 = 0
    logic [8:0]  ring_waddr, ring_raddr;
    assign x          = $signed(reg_wdata[15:0]);
    assign pc         = plast_q + {{9{x[15]}}, x};
    assign hist_new   = (hist_q == 9'd256) ? 9'd256 : hist_q + 9'd1;
    assign n_eff      = (n_q < hist_new) ? n_q : hist_new;
    assign p0_zero    = (hist_q != 9'd256) && (n_eff == hist_new);
    assign ring_waddr = cnt_q[8:0] + 9'd1;
    assign ring_raddr = cnt_q[8:0] + 9'd1 - n_eff;

    // 前缀和环：512 × 25，按样本序号模 512 寻址。读地址 c-n 与写地址 c 永不相同（1 ≤ n ≤ 256）。
    (* ramstyle = "M20K, no_rw_check" *) logic [24:0] ring_mem [0:511];
    logic [24:0] ring_q;
    always_ff @(posedge clk) begin
        if (accept) ring_mem[ring_waddr] <= pc;
        ring_q <= ring_mem[ring_raddr];
    end

    // ------------------------------------------------------------------
    // 流水线 A 级：接受沿锁存
    // ------------------------------------------------------------------
    logic        a_valid;
    logic [24:0] a_pc;
    logic [8:0]  a_n;
    logic        a_zero;
    logic [15:0] a_seq;

    always_ff @(posedge clk) begin
        if (!rst_n) a_valid <= 1'b0;
        else        a_valid <= accept & ~clear_hist;   // 同沿不会同时有，写全以示意
        a_pc   <= pc;
        a_n    <= n_eff;
        a_zero <= p0_zero;
        a_seq  <= cnt_q;
    end

    // B 级（组合）：S、|S|、被除数 D = 2|S| + n，除数 d = 2n
    logic [24:0] s_sum;
    logic        s_neg;
    logic [24:0] s_mag;
    logic [24:0] dvd;
    assign s_sum = a_pc - (a_zero ? 25'd0 : ring_q);
    assign s_neg = s_sum[24];
    assign s_mag = s_neg ? (25'd0 - s_sum) : s_sum;          // ≤ 2^23
    assign dvd   = {s_mag[23:0], 1'b0} + {16'd0, a_n};        // ≤ 2^24 + 256

    // ------------------------------------------------------------------
    // 除法流水：级 0 由 A 级装入，级 i+1 由级 i 做一位恢复除法。级 17 保存商。
    //   rem < d ≤ 512（9 位）；w 先装 D 的低 17 位，逐级左移、低位移入商位。
    // ------------------------------------------------------------------
    logic [DIV_STAGES:0] sv;                     // 每级有效位
    logic [8:0]  srem [0:DIV_STAGES];
    logic [16:0] sw   [0:DIV_STAGES];
    logic [8:0]  sn   [0:DIV_STAGES];            // n（d = 2n）
    logic        sneg [0:DIV_STAGES];
    logic [15:0] sseq [0:DIV_STAGES];

    always_ff @(posedge clk) begin
        if (!rst_n || clear_hist) begin
            sv <= '0;
        end else begin
            sv <= {sv[DIV_STAGES-1:0], a_valid};
        end
    end

    // 每级一位：t = {rem, w 的最高位}；t ≥ d 则减 d、商位 1
    logic [9:0]  dt   [0:DIV_STAGES-1];
    logic [9:0]  dd   [0:DIV_STAGES-1];
    logic        dge  [0:DIV_STAGES-1];
    logic [9:0]  ddif [0:DIV_STAGES-1];
    always_comb begin
        for (int i = 0; i < DIV_STAGES; i++) begin
            dt[i]   = {srem[i], sw[i][16]};
            dd[i]   = {sn[i], 1'b0};
            dge[i]  = (dt[i] >= dd[i]);
            ddif[i] = dt[i] - dd[i];
        end
    end

    always_ff @(posedge clk) begin
        srem[0] <= {1'b0, dvd[24:17]};   // < d（因为商 < 2^17）
        sw[0]   <= dvd[16:0];
        sn[0]   <= a_n;
        sneg[0] <= s_neg;
        sseq[0] <= a_seq;
        for (int i = 0; i < DIV_STAGES; i++) begin
            srem[i+1] <= dge[i] ? ddif[i][8:0] : dt[i][8:0];
            sw[i+1]   <= {sw[i][15:0], dge[i]};
            sn[i+1]   <= sn[i];
            sneg[i+1] <= sneg[i];
            sseq[i+1] <= sseq[i];
        end
    end

    // 最后一级：带符号的平均值，写输出缓冲（DONE）。CLEAR_HIST 同沿时作废。
    logic [15:0] avg;
    assign avg  = sneg[DIV_STAGES] ? (16'd0 - sw[DIV_STAGES][15:0]) : sw[DIV_STAGES][15:0];
    assign done = sv[DIV_STAGES] & ~clear_hist & rst_n;

    // ------------------------------------------------------------------
    // 输出缓冲：1024 × 41 {SEQ, n, avg}。读口寄存，每拍读 rd_ptr（沿之前）。
    // 同址读写只在 READY == 0 时发生，那时读出的值不用。
    // ------------------------------------------------------------------
    (* ramstyle = "M20K, no_rw_check" *) logic [40:0] obuf_mem [0:1023];
    logic [40:0] obuf_q;
    always_ff @(posedge clk) begin
        if (done) obuf_mem[wr_ptr_q] <= {sseq[DIV_STAGES], sn[DIV_STAGES], avg};
        obuf_q <= obuf_mem[rd_ptr_q];
    end

    // ------------------------------------------------------------------
    // 计数器与标志
    // ------------------------------------------------------------------
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            n_q        <= 9'd1;
            ready_q    <= '0;
            occ_q      <= '0;
            hist_q     <= '0;
            cnt_q      <= '0;
            plast_q    <= '0;
            ovf_q      <= 1'b0;
            nerr_q     <= 1'b0;
            drop_q     <= '0;
            accepted_q <= '0;
            popped_q   <= '0;
            wr_ptr_q   <= '0;
            rd_ptr_q   <= '0;
        end else begin
            // N
            if (wr_n) begin
                if (n_valid) n_q <= reg_wdata[8:0];
            end
            // 历史、缓冲
            if (clear_hist) begin
                ready_q  <= '0;
                occ_q    <= '0;
                hist_q   <= '0;
                cnt_q    <= '0;
                plast_q  <= '0;
                wr_ptr_q <= '0;
                rd_ptr_q <= '0;
            end else begin
                ready_q <= ready_q + {10'd0, done} - {10'd0, pop};
                occ_q   <= occ_q   + {10'd0, accept} - {10'd0, pop};
                if (accept) begin
                    hist_q  <= hist_new;
                    cnt_q   <= cnt_q + 16'd1;
                    plast_q <= pc;
                end
                if (done) wr_ptr_q <= wr_ptr_q + 10'd1;
                if (pop)  rd_ptr_q <= rd_ptr_q + 10'd1;
            end
            if (accept) accepted_q <= accepted_q + 64'd1;
            if (pop)    popped_q   <= popped_q + 64'd1;
            // 标志
            if (clear_flags) begin
                ovf_q  <= 1'b0;
                nerr_q <= 1'b0;
                drop_q <= '0;
            end else begin
                if (drop) begin
                    ovf_q <= 1'b1;
                    if (drop_q != 32'hFFFF_FFFF) drop_q <= drop_q + 32'd1;
                end
                if (wr_n && !n_valid) nerr_q <= 1'b1;
            end
        end
    end

    // ------------------------------------------------------------------
    // 读通路：沿 k 采样（沿之前的状态），沿 k+1 打出，应答在采样沿之后第 2 拍
    // ------------------------------------------------------------------
    logic [63:0] status_w;
    assign status_w = {13'd0, (occ_q != ready_q), nerr_q, ovf_q,
                       7'd0, hist_q, 5'd0, occ_q, 5'd0, ready_q};

    logic        r1_valid, r1_is_out, r1_out_ok;
    logic [63:0] r1_data;
    logic        rv_q;
    logic [63:0] rd_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            r1_valid <= 1'b0;
            rv_q     <= 1'b0;
        end else begin
            r1_valid <= rd_en;
            rv_q     <= r1_valid;
        end
        r1_is_out <= (reg_addr == 18'd4);
        r1_out_ok <= (ready_q != 11'd0);
        case (reg_addr)
            18'd0:   r1_data <= ID_VALUE;
            18'd2:   r1_data <= {55'd0, n_q};
            18'd5:   r1_data <= status_w;
            18'd6:   r1_data <= {32'd0, drop_q};
            18'd7:   r1_data <= accepted_q;
            18'd8:   r1_data <= popped_q;
            default: r1_data <= 64'd0;
        endcase
        if (r1_is_out) begin
            rd_q <= r1_out_ok ? {1'b1, 15'd0, obuf_q[40:25], 7'd0, obuf_q[24:16], obuf_q[15:0]} : 64'd0;
        end else begin
            rd_q <= r1_data;
        end
    end

    assign reg_rdata  = rd_q;
    assign reg_rvalid = rv_q & rst_n;

    // 未用的位（-Wall）
    logic unused_ok;
    assign unused_ok = ^{srem[DIV_STAGES], sw[DIV_STAGES][16], s_mag[24], ddif[0][9]};
endmodule
