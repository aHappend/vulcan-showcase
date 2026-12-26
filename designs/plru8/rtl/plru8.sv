// plru8: 64 组 x 7 位树形伪 LRU 替换状态单元，softreg shell 顶层。
// 规则与寄存器表见 spec/architecture.md 第 3-6 节；实现说明见 notes/design.md。
module plru8 (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        reg_read,
  input  logic        reg_write,
  input  logic [17:0] reg_addr,
  /* verilator lint_off UNUSEDSIGNAL */
  input  logic [63:0] reg_wdata,   // 只用 [10:8] 和 [5:0]，其余位按 spec 忽略
  /* verilator lint_on UNUSEDSIGNAL */
  output logic [63:0] reg_rdata,
  output logic        reg_rvalid
);

  // ---------------- 寄存器索引（18 位全译码） ----------------
  localparam logic [17:0] A_ID           = 18'h00000;
  localparam logic [17:0] A_ACCESS       = 18'h00001;
  localparam logic [17:0] A_SEL          = 18'h00002;
  localparam logic [17:0] A_REPL_SEL     = 18'h00003;
  localparam logic [17:0] A_STATE_SEL    = 18'h00004;
  localparam logic [17:0] A_CLEAR        = 18'h00005;
  localparam logic [17:0] A_ACCESS_COUNT = 18'h00006;
  localparam logic [17:0] A_CLEAR_COUNT  = 18'h00007;
  localparam logic [11:0] W_REPL         = 12'h001;   // 0x040..0x07F
  localparam logic [11:0] W_STATE        = 12'h002;   // 0x080..0x0BF
  localparam logic [63:0] ID_VALUE       = 64'h0000_0000_504C_5238; // "PLR8"

  // ---------------- 替换规则（spec 第 3 节） ----------------
  // victim：w2 = s[0]；w1 = w2 ? s[2] : s[1]；w0 = s[3 + 2*w2 + w1]
  function automatic logic [2:0] victim(input logic [6:0] s);
    logic w2, w1, w0;
    w2 = s[0];
    w1 = w2 ? s[2] : s[1];
    case ({w2, w1})
      2'b00:   w0 = s[3];
      2'b01:   w0 = s[4];
      2'b10:   w0 = s[5];
      default: w0 = s[6];
    endcase
    return {w2, w1, w0};
  endfunction

  // 访问第 w 路：s[0] <- ~w2；s[1+w2] <- ~w1；s[3+2*w2+w1] <- ~w0；其余位不变
  function automatic logic [6:0] touch(input logic [6:0] s, input logic [2:0] w);
    logic [6:0] n;
    n    = s;
    n[0] = ~w[2];
    if (w[2]) n[2] = ~w[1];
    else      n[1] = ~w[1];
    case (w[2:1])
      2'b00:   n[3] = ~w[0];
      2'b01:   n[4] = ~w[0];
      2'b10:   n[5] = ~w[0];
      default: n[6] = ~w[0];
    endcase
    return n;
  endfunction

  // ---------------- 状态 ----------------
  logic [6:0]  state [64];
  logic [5:0]  sel_q;
  logic [8:0]  last_acc_q;      // {way[2:0], set[5:0]}
  logic [63:0] access_count_q;
  logic [63:0] clear_count_q;

  // 复位期间总线一律忽略（spec 第 1、5 节）
  logic wr_access, wr_sel, wr_clear, rd;
  assign wr_access = rst_n && reg_write && (reg_addr == A_ACCESS);
  assign wr_sel    = rst_n && reg_write && (reg_addr == A_SEL);
  assign wr_clear  = rst_n && reg_write && (reg_addr == A_CLEAR);
  assign rd        = rst_n && reg_read;

  logic [5:0] acc_set;
  logic [2:0] acc_way;
  assign acc_set = reg_wdata[5:0];
  assign acc_way = reg_wdata[10:8];

  // 写在沿 t 生效：ACCESS 只改目标组；CLEAR 一拍清全部 64 组（两者不可能同拍）
  always_ff @(posedge clk) begin
    for (int s = 0; s < 64; s++) begin
      if (!rst_n || wr_clear)
        state[s] <= 7'd0;
      else if (wr_access && (acc_set == 6'(s)))
        state[s] <= touch(state[s], acc_way);
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      sel_q          <= '0;
      last_acc_q     <= '0;
      access_count_q <= '0;
      clear_count_q  <= '0;
    end else begin
      if (wr_sel)    sel_q <= reg_wdata[5:0];
      if (wr_access) begin
        last_acc_q     <= {acc_way, acc_set};
        access_count_q <= access_count_q + 64'd1;
      end
      if (wr_clear)  clear_count_q <= clear_count_q + 64'd1;
    end
  end

  // ---------------- 读：固定 1 拍应答，读沿 t 之前的值 ----------------
  logic [6:0]  sel_state;
  logic [6:0]  win_state;
  logic [63:0] rdata_d;
  assign sel_state = state[sel_q];
  assign win_state = state[reg_addr[5:0]];

  always_comb begin
    rdata_d = '0;
    case (reg_addr)
      A_ID:           rdata_d = ID_VALUE;
      A_ACCESS:       rdata_d = {53'd0, last_acc_q[8:6], 2'b00, last_acc_q[5:0]};
      A_SEL:          rdata_d = {58'd0, sel_q};
      A_REPL_SEL:     rdata_d = {61'd0, victim(sel_state)};
      A_STATE_SEL:    rdata_d = {57'd0, sel_state};
      A_ACCESS_COUNT: rdata_d = access_count_q;
      A_CLEAR_COUNT:  rdata_d = clear_count_q;
      default: begin
        if (reg_addr[17:6] == W_REPL)       rdata_d = {61'd0, victim(win_state)};
        else if (reg_addr[17:6] == W_STATE) rdata_d = {57'd0, win_state};
        else                                rdata_d = '0;  // 未定义地址（含 CLEAR）读 0
      end
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      reg_rvalid <= 1'b0;
      reg_rdata  <= '0;
    end else begin
      reg_rvalid <= rd;
      if (rd) reg_rdata <= rdata_d;
    end
  end

endmodule
