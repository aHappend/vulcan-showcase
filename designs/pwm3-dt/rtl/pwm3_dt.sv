// pwm3_dt: softreg 顶层（spec/architecture.md 第 1、4、5 节）。
// 主机寄存器 -> u_pwm（pwm3_core）直接相连；统计逻辑只观察 u_pwm 的输出端口，
// 在沿 n+1 处理第 n 拍的输出。读延迟 1；WAIT 窗口 0x2000..0x21FF 在第 t+959 拍应答并返回索引。
module pwm3_dt (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        reg_read,
  input  logic        reg_write,
  input  logic [17:0] reg_addr,
  input  logic [63:0] reg_wdata,
  output logic [63:0] reg_rdata,
  output logic        reg_rvalid
);

  // ---------------------------------------------------------------------------------------------
  // 寄存器索引
  // ---------------------------------------------------------------------------------------------
  localparam logic [17:0] A_ID      = 18'h00000;
  localparam logic [17:0] A_CTRL    = 18'h00020;
  localparam logic [17:0] A_PERIOD  = 18'h00021;
  localparam logic [17:0] A_CMP0    = 18'h00022;
  localparam logic [17:0] A_CMP1    = 18'h00023;
  localparam logic [17:0] A_CMP2    = 18'h00024;
  localparam logic [17:0] A_DEAD    = 18'h00025;
  localparam logic [17:0] A_CLEAR   = 18'h00026;
  localparam logic [17:0] A_HCNT0   = 18'h00030;
  localparam logic [17:0] A_HCNT1   = 18'h00031;
  localparam logic [17:0] A_HCNT2   = 18'h00032;
  localparam logic [17:0] A_LCNT0   = 18'h00033;
  localparam logic [17:0] A_LCNT1   = 18'h00034;
  localparam logic [17:0] A_LCNT2   = 18'h00035;
  localparam logic [17:0] A_MINGAP0 = 18'h00038;
  localparam logic [17:0] A_MINGAP1 = 18'h00039;
  localparam logic [17:0] A_MINGAP2 = 18'h0003A;
  localparam logic [17:0] A_OVL0    = 18'h0003C;
  localparam logic [17:0] A_OVL1    = 18'h0003D;
  localparam logic [17:0] A_OVL2    = 18'h0003E;
  localparam logic [17:0] A_STATUS  = 18'h00040;
  localparam logic [17:0] A_PERIODS = 18'h00041;
  localparam logic [17:0] A_ACT_PD  = 18'h00042;
  localparam logic [17:0] A_ACT_CMP = 18'h00043;
  localparam logic [8:0]  A_WAIT_HI = 9'h010;          // reg_addr[17:9]：0x2000..0x21FF

  localparam logic [63:0] ID_VALUE  = 64'h5057_4D33_4454_0001;
  localparam logic [9:0]  WAIT_LAST = 10'd959;         // 读沿 t 置 1，沿 t+959 看到 959 时应答

  // ---------------------------------------------------------------------------------------------
  // 主机寄存器（直接接 u_pwm）
  // ---------------------------------------------------------------------------------------------
  logic        ctrl_en, ctrl_estop;
  logic [15:0] period_r;
  logic [15:0] cmp_r [3];
  logic [7:0]  dead_r;

  logic wr_clear;
  assign wr_clear = reg_write && (reg_addr == A_CLEAR);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      ctrl_en    <= 1'b0;
      ctrl_estop <= 1'b0;
      period_r   <= 16'h03E8;
      cmp_r[0]   <= 16'd0;
      cmp_r[1]   <= 16'd0;
      cmp_r[2]   <= 16'd0;
      dead_r     <= 8'h10;
    end else if (reg_write) begin
      case (reg_addr)
        A_CTRL:   begin ctrl_en <= reg_wdata[0]; ctrl_estop <= reg_wdata[1]; end
        A_PERIOD: period_r <= reg_wdata[15:0];
        A_CMP0:   cmp_r[0] <= reg_wdata[15:0];
        A_CMP1:   cmp_r[1] <= reg_wdata[15:0];
        A_CMP2:   cmp_r[2] <= reg_wdata[15:0];
        A_DEAD:   dead_r   <= reg_wdata[7:0];
        default:  ;
      endcase
    end
  end

  // ---------------------------------------------------------------------------------------------
  // PWM 核心
  // ---------------------------------------------------------------------------------------------
  logic [2:0]  p_h, p_l;
  logic        p_zero, p_run, p_active;
  logic [15:0] p_act_period;
  logic [47:0] p_act_cmp;
  logic [7:0]  p_act_dead;

  pwm3_core u_pwm (
    .clk        (clk),
    .rst_n      (rst_n),
    .en         (ctrl_en),
    .period     (period_r),
    .cmp0       (cmp_r[0]),
    .cmp1       (cmp_r[1]),
    .cmp2       (cmp_r[2]),
    .dead       (dead_r),
    .estop      (ctrl_estop),
    .pwm_h      (p_h),
    .pwm_l      (p_l),
    .zero       (p_zero),
    .run        (p_run),
    .active     (p_active),
    .act_period (p_act_period),
    .act_cmp    (p_act_cmp),
    .act_dead   (p_act_dead)
  );

  // ---------------------------------------------------------------------------------------------
  // 统计（第 5 节）：每个沿处理 u_pwm 上一拍（端口当前值）的输出
  // ---------------------------------------------------------------------------------------------
  localparam logic [1:0] S_NONE = 2'd0;   // 没有有效的“上一次打开的边”
  localparam logic [1:0] S_H    = 2'd1;
  localparam logic [1:0] S_L    = 2'd2;

  // 5.1 快照
  logic        v_q;
  logic [16:0] acc_h [3], acc_l [3];
  logic [16:0] snap_h[3], snap_l[3];

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      v_q <= 1'b0;
      for (int i = 0; i < 3; i++) begin
        acc_h[i]  <= 17'd0;
        acc_l[i]  <= 17'd0;
        snap_h[i] <= 17'd0;
        snap_l[i] <= 17'd0;
      end
    end else if (!p_run) begin
      v_q <= 1'b0;
      for (int i = 0; i < 3; i++) begin
        acc_h[i] <= 17'd0;
        acc_l[i] <= 17'd0;
      end
    end else if (p_zero) begin
      v_q <= 1'b1;
      for (int i = 0; i < 3; i++) begin
        if (v_q) begin
          snap_h[i] <= acc_h[i];
          snap_l[i] <= acc_l[i];
        end
        acc_h[i] <= {16'd0, p_h[i]};
        acc_l[i] <= {16'd0, p_l[i]};
      end
    end else begin
      for (int i = 0; i < 3; i++) begin
        acc_h[i] <= acc_h[i] + {16'd0, p_h[i]};
        acc_l[i] <= acc_l[i] + {16'd0, p_l[i]};
      end
    end
  end

  // 5.4 清零：立即（CLEAR bit0）或预约到下一个边界（CLEAR bit1）
  logic resv_q;
  logic clr_now;
  assign clr_now = (wr_clear && reg_wdata[0]) || (resv_q && p_zero);

  always_ff @(posedge clk) begin
    if (!rst_n)
      resv_q <= 1'b0;
    else if (wr_clear && reg_wdata[1])
      resv_q <= 1'b1;                       // 同一沿的新预约留到之后的边界
    else if (resv_q && p_zero)
      resv_q <= 1'b0;
  end

  // 5.2 最小死区间隔、5.3 重叠计数
  logic [1:0]  last_q [3];
  logic [15:0] gcnt_q [3];                  // 内部间隔计数，饱和于 0xFFFE
  logic [15:0] mingap_q[3];
  logic [31:0] ovl_q  [3];
  logic        rec    [3];                  // 本沿记录一个间隔 gcnt_q
  logic        ovl_ev [3];
  logic [15:0] mg_base[3];
  logic [31:0] ov_base[3];

  always_comb begin
    for (int i = 0; i < 3; i++) begin
      rec[i]     = p_active && (( p_h[i] && !p_l[i] && last_q[i] == S_L) ||
                                (!p_h[i] &&  p_l[i] && last_q[i] == S_H));
      ovl_ev[i]  = p_h[i] && p_l[i];
      mg_base[i] = clr_now ? 16'hFFFF : mingap_q[i];
      ov_base[i] = clr_now ? 32'd0 : ovl_q[i];
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      for (int i = 0; i < 3; i++) begin
        last_q[i]   <= S_NONE;
        gcnt_q[i]   <= 16'd0;
        mingap_q[i] <= 16'hFFFF;
        ovl_q[i]    <= 32'd0;
      end
    end else begin
      for (int i = 0; i < 3; i++) begin
        // 间隔跟踪
        if (!p_active) begin
          last_q[i] <= S_NONE;                          // 有一拍 active=0，正在进行的间隔作废
        end else if (p_h[i] && !p_l[i]) begin
          last_q[i] <= S_H;
          gcnt_q[i] <= 16'd0;
        end else if (!p_h[i] && p_l[i]) begin
          last_q[i] <= S_L;
          gcnt_q[i] <= 16'd0;
        end else if (!p_h[i] && !p_l[i]) begin
          if (gcnt_q[i] != 16'hFFFE)
            gcnt_q[i] <= gcnt_q[i] + 16'd1;
        end else begin
          last_q[i] <= S_NONE;                          // 两边同时为 1（互锁下不会出现）
        end
        // 最小间隔（同一沿的记录算在清零之后）
        if (rec[i] && (gcnt_q[i] < mg_base[i]))
          mingap_q[i] <= gcnt_q[i];
        else
          mingap_q[i] <= mg_base[i];
        // 重叠计数，饱和
        if (ovl_ev[i] && (ov_base[i] != 32'hFFFF_FFFF))
          ovl_q[i] <= ov_base[i] + 32'd1;
        else
          ovl_q[i] <= ov_base[i];
      end
    end
  end

  // PERIODS：在沿 n+1 计第 n 拍的 zero(n)，回绕
  logic [31:0] periods_q;
  always_ff @(posedge clk) begin
    if (!rst_n)
      periods_q <= 32'd0;
    else if (p_zero)
      periods_q <= periods_q + 32'd1;
  end

  // ---------------------------------------------------------------------------------------------
  // 读：普通读延迟 1；WAIT 读第 t+959 拍应答
  // ---------------------------------------------------------------------------------------------
  logic [63:0] rmux;
  logic        is_wait;
  assign is_wait = (reg_addr[17:9] == A_WAIT_HI);

  always_comb begin
    rmux = 64'd0;
    case (reg_addr)
      A_ID:      rmux = ID_VALUE;
      A_CTRL:    rmux = {62'd0, ctrl_estop, ctrl_en};
      A_PERIOD:  rmux = {48'd0, period_r};
      A_CMP0:    rmux = {48'd0, cmp_r[0]};
      A_CMP1:    rmux = {48'd0, cmp_r[1]};
      A_CMP2:    rmux = {48'd0, cmp_r[2]};
      A_DEAD:    rmux = {56'd0, dead_r};
      A_CLEAR:   rmux = {62'd0, resv_q, 1'b0};
      A_HCNT0:   rmux = {47'd0, snap_h[0]};
      A_HCNT1:   rmux = {47'd0, snap_h[1]};
      A_HCNT2:   rmux = {47'd0, snap_h[2]};
      A_LCNT0:   rmux = {47'd0, snap_l[0]};
      A_LCNT1:   rmux = {47'd0, snap_l[1]};
      A_LCNT2:   rmux = {47'd0, snap_l[2]};
      A_MINGAP0: rmux = {48'd0, mingap_q[0]};
      A_MINGAP1: rmux = {48'd0, mingap_q[1]};
      A_MINGAP2: rmux = {48'd0, mingap_q[2]};
      A_OVL0:    rmux = {32'd0, ovl_q[0]};
      A_OVL1:    rmux = {32'd0, ovl_q[1]};
      A_OVL2:    rmux = {32'd0, ovl_q[2]};
      A_STATUS:  rmux = {49'd0, p_l, 1'b0, p_h, 5'd0, resv_q, (p_run && !p_active), p_run};
      A_PERIODS: rmux = {32'd0, periods_q};
      A_ACT_PD:  rmux = {40'd0, p_act_dead, p_act_period};
      A_ACT_CMP: rmux = {16'd0, p_act_cmp};
      default:   rmux = 64'd0;
    endcase
  end

  logic        pend_q;
  logic [9:0]  wcnt_q;
  logic [17:0] waddr_q;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      reg_rvalid <= 1'b0;
      reg_rdata  <= 64'd0;
      pend_q     <= 1'b0;
      wcnt_q     <= 10'd0;
      waddr_q    <= 18'd0;
    end else begin
      reg_rvalid <= 1'b0;
      if (pend_q) begin
        // 挂起中：到来的读忽略
        if (wcnt_q == WAIT_LAST) begin
          reg_rvalid <= 1'b1;
          reg_rdata  <= {46'd0, waddr_q};
          pend_q     <= 1'b0;
        end else begin
          wcnt_q <= wcnt_q + 10'd1;
        end
      end else if (reg_read) begin
        if (is_wait) begin
          pend_q  <= 1'b1;
          wcnt_q  <= 10'd1;
          waddr_q <= reg_addr;
        end else begin
          reg_rvalid <= 1'b1;
          reg_rdata  <= rmux;
        end
      end
    end
  end

  // reg_wdata 只用低位
  /* verilator lint_off UNUSEDSIGNAL */
  logic unused_wdata;
  assign unused_wdata = ^reg_wdata[63:16];
  /* verilator lint_on UNUSEDSIGNAL */

endmodule
