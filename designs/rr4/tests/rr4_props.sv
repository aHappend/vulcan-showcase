// rr4 的形式属性包装模块（Verifier 写，依据合同 v1 与 spec/architecture.md 第 5 节）。
// 只例化 rr4、只读它的端口 clk rst req grant；辅助寄存器只由端口信号驱动。
// 每个任务由 .sby 的 [script] 用一个宏选出它的断言或 cover：
//   P_<ID>：<id>__prove 的断言（mode prove，abc pdr）
//   C_<ID>：<id>__cover 的 cover（mode cover，smtbmc）
//   P_AUX_RST：辅助任务 aux_rst_grant0__prove（不计入需求）
// 每个任务都要在恒 0、恒 1 两个空设计上失败，靠哪条见 notes/test-plan.md 的表。
module rr4_props (
    input wire       clk,
    input wire       rst,
    input wire [3:0] req
);
    wire [3:0] grant;

    rr4 dut (
        .clk  (clk),
        .rst  (rst),
        .req  (req),
        .grant(grant)
    );

    // ---------------- 从复位开始 ----------------
    reg f_init = 1'b1;
    always @(posedge clk) f_init <= 1'b0;
    always @* if (f_init) assume (rst);

    // ---------------- 端口上的组合性质 ----------------
    wire p_mutex     = ((grant & (grant - 4'd1)) == 4'd0);          // 至多一位为 1
    wire p_grant_req = ((grant & ~req) == 4'd0);                     // 只给当拍请求者
    wire p_no_idle   = rst || (req == 4'd0) || (grant != 4'd0);      // 非复位拍有请求必有授权
    wire p_rst_zero  = !rst || (grant == 4'd0);                      // 复位拍 grant=0（辅助）

    // ---------------- FAIR：滑动窗口等待计数 w[i]（spec 5.1） ----------------
    // w[i]：到本拍之前，req[i] 已连续多少拍为 1 且没拿到 grant[i]；3 位，饱和于 7。
    reg [2:0] w0 = 3'd0, w1 = 3'd0, w2 = 3'd0, w3 = 3'd0;
    function [2:0] w_next(input r, input g, input [2:0] w);
        w_next = (r && !g) ? ((w == 3'd7) ? 3'd7 : w + 3'd1) : 3'd0;
    endfunction
    always @(posedge clk) begin
        if (rst) begin
            w0 <= 3'd0; w1 <= 3'd0; w2 <= 3'd0; w3 <= 3'd0;
        end else begin
            w0 <= w_next(req[0], grant[0], w0);
            w1 <= w_next(req[1], grant[1], w1);
            w2 <= w_next(req[2], grant[2], w2);
            w3 <= w_next(req[3], grant[3], w3);
        end
    end
    // 主断言：仍在请求且已等满 3 拍（这是第 4 拍）时必须授权
    wire p_fair0 = rst || !(req[0] && w0 == 3'd3) || grant[0];
    wire p_fair1 = rst || !(req[1] && w1 == 3'd3) || grant[1];
    wire p_fair2 = rst || !(req[2] && w2 == 3'd3) || grant[2];
    wire p_fair3 = rst || !(req[3] && w3 == 3'd3) || grant[3];
    // 推论：w[i] 永远到不了 4
    wire p_wbound = (w0 <= 3'd3) && (w1 <= 3'd3) && (w2 <= 3'd3) && (w3 <= 3'd3);

    // ---------------- RESET_START：复位后首次仲裁标志（spec 5.2） ----------------
    reg first = 1'b1;
    always @(posedge clk) begin
        if (rst)               first <= 1'b1;
        else if (req != 4'd0)  first <= 1'b0;
    end
    wire [3:0] req_low = req & (~req + 4'd1);                        // req 中编号最小的一位
    wire p_reset_start = rst || !first || (req == 4'd0) || (grant == req_low);

    // cover 用：中途复位时“指针”不为 0（复位前最后一次授权是 grant[0]，指针应为 1）
    reg last_g0 = 1'b0;   // 最近一次非复位授权是 0001
    reg rerst1  = 1'b0;   // 在 last_g0=1 时发生过复位
    always @(posedge clk) begin
        if (!rst && grant != 4'd0) last_g0 <= (grant == 4'b0001);
        if (rst && last_g0)        rerst1  <= 1'b1;
    end

    // ======================================================================
    always @(posedge clk) begin
`ifdef P_MUTEX
        assert (p_mutex);          // 本性质；恒 1 失败
        assert (p_no_idle);        // 真性质；恒 0 失败
`endif
`ifdef P_GRANT_REQ
        assert (p_grant_req);      // 本性质；恒 1 失败（req 不全为 1）
        assert (p_no_idle);        // 真性质；恒 0 失败
`endif
`ifdef P_NO_IDLE
        assert (p_no_idle);        // 本性质；恒 0 失败
        assert (p_mutex);          // 真性质；恒 1 失败
        assert (p_grant_req);      // 真性质；恒 1 失败
`endif
`ifdef P_FAIR
        assert (p_fair0);          // 本性质；恒 0 失败（第 4 拍仍无授权）
        assert (p_fair1);
        assert (p_fair2);
        assert (p_fair3);
        assert (p_wbound);         // 推论；恒 0 也失败
        assert (p_mutex);          // 真性质；恒 1 失败
`endif
`ifdef P_RESET_START
        assert (p_reset_start);    // 本性质；恒 0 失败，恒 1 失败（req 多位）
        assert (p_mutex);          // 真性质；恒 1 失败
`endif
`ifdef P_AUX_RST
        assert (p_rst_zero);       // 复位拍 grant=0；恒 1 失败
        assert (p_no_idle);        // 真性质；恒 0 失败
`endif

        // ---------------- cover：两个空设计都到达不了的端口状态 ----------------
`ifdef C_MUTEX
        // 四路全请求时 grant 逐一取到每一个 one-hot 值
        cover (!rst && req == 4'b1111 && grant == 4'b0001);
        cover (!rst && req == 4'b1111 && grant == 4'b0010);
        cover (!rst && req == 4'b1111 && grant == 4'b0100);
        cover (!rst && req == 4'b1111 && grant == 4'b1000);
`endif
`ifdef C_GRANT_REQ
        // 部分请求时 grant 落在请求者上（且不是编号最小的那个）
        cover (!rst && req == 4'b1010 && grant == 4'b1000);
        cover (!rst && req == 4'b0101 && grant == 4'b0100);
`endif
`ifdef C_NO_IDLE
        cover (!rst && req == 4'b1111 && grant == 4'b0010);
        cover (!rst && req == 4'b1000 && grant == 4'b1000);
`endif
`ifdef C_FAIR
        // 紧上界：等满 3 拍、第 4 拍才拿到（3 拍不够），四个 i 都 cover
        cover (!rst && req[0] && w0 == 3'd3 && grant[0]);
        cover (!rst && req[1] && w1 == 3'd3 && grant[1]);
        cover (!rst && req[2] && w2 == 3'd3 && grant[2]);
        cover (!rst && req[3] && w3 == 3'd3 && grant[3]);
`endif
`ifdef C_RESET_START
        // 首次仲裁，req 多位，grant 恰为最低位且不是 0001
        cover (!rst && first && req == 4'b1100 && grant == 4'b0100);
        // 运行中途复位（复位前指针应为 1），撤销后首次仲裁 req=1111 仍给 0001
        cover (!rst && first && rerst1 && req == 4'b1111 && grant == 4'b0001);
`endif
    end
endmodule
