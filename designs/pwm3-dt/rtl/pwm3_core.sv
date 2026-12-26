// pwm3_core: 三相互补、中心对齐 PWM 核心（spec/architecture.md 第 2、3 节）。
// 顶层 pwm3_dt 里的实例名为 u_pwm。
//
// 时序约定（spec 0、3.1）：en、estop、period、cmp*、dead 在每个沿直接采样（顶层主机寄存器的当前值），
// 本模块内部不再把它们打一拍；第 n 拍的全部输出都是沿 n 更新的寄存器。
//
// 实现要点：
// - 状态：mode_q（STOP/RUN）、相位 k_q（0..2Pe-1）、生效配置 ap/ac/ad、急停保持 hold_q、
//   每对上一拍的参考 ref_q 和参考连续长度 rl_q（1..256 饱和）。
// - 边界锁存时同时预存 pe_q = max(P,1)、lim_q = 2Pe-1，以及每相 hiall_q = (C >= Pe)、thr_q = Pe - C：
//   参考 HI 当且仅当 t + C >= Pe，即 hiall || t >= thr。这样非边界拍的参考只依赖寄存器，
//   边界拍（K=0，t=0）的参考只依赖输入（HI 当且仅当 C >= Pe），两条路径并行后再选。
// - 最后一级（interlock）：输出寄存器 D 端 hc&~lc&~estop / lc&~hc&~estop，端口直接是这两个寄存器。
module pwm3_core (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        en,
  input  logic [15:0] period,
  input  logic [15:0] cmp0,
  input  logic [15:0] cmp1,
  input  logic [15:0] cmp2,
  input  logic [7:0]  dead,
  input  logic        estop,
  output logic [2:0]  pwm_h,
  output logic [2:0]  pwm_l,
  output logic        zero,
  output logic        run,
  output logic        active,
  output logic [15:0] act_period,
  output logic [47:0] act_cmp,
  output logic [7:0]  act_dead
);

  // 参考电平编码
  localparam logic [1:0] R_OFF = 2'd0;
  localparam logic [1:0] R_HI  = 2'd1;
  localparam logic [1:0] R_LO  = 2'd2;

  // ---------------------------------------------------------------------------------------------
  // 状态寄存器
  // ---------------------------------------------------------------------------------------------
  logic        mode_q;          // 1 = RUN
  logic [16:0] k_q;             // 相位 K
  logic [15:0] ap_q;            // 生效的 P（原始值）
  logic [15:0] pe_q;            // max(ap_q, 1)
  logic [16:0] lim_q;           // 2*pe_q - 1
  logic [15:0] ac_q   [3];      // 生效的 C（原始值）
  logic        hiall_q[3];      // ac >= pe
  logic [15:0] thr_q  [3];      // pe - ac（hiall=0 时有效）
  logic [7:0]  ad_q;            // 生效的 D
  logic        hold_q;          // 急停保持
  logic [1:0]  ref_q  [3];      // 上一拍的参考
  logic [8:0]  rl_q   [3];      // 参考连续长度 1..256
  logic [2:0]  ph_q, pl_q;      // 输出寄存器
  logic        zero_q, active_q;

  // ---------------------------------------------------------------------------------------------
  // 下一状态（沿 n 的计算；*_d 是第 n 拍的值）
  // ---------------------------------------------------------------------------------------------
  logic        bnd;             // 第 n 拍是周期边界
  logic        mode_d;
  logic [16:0] k_d;
  logic        hold_d, active_d;

  // 输入侧：边界时要锁存的值
  logic [15:0] cmp_in [3];
  logic [15:0] pe_in;
  logic [16:0] lim_in;
  logic        hiall_in[3];
  logic [15:0] thr_in [3];

  // 非边界的运行路径：k_q+1 处的三角相位
  logic [16:0] k_inc;
  logic [16:0] t_dn;            // lim_q - k_inc
  logic [15:0] t_run;
  logic        hi_run[3];

  // 第 n 拍的参考、连续长度、死区判断
  logic [1:0]  ref_d [3];
  logic [8:0]  rl_d  [3];
  logic [7:0]  ad_d;
  logic [2:0]  hc, lc;

  always_comb begin
    cmp_in[0] = cmp0;
    cmp_in[1] = cmp1;
    cmp_in[2] = cmp2;
    pe_in     = (period == 16'd0) ? 16'd1 : period;
    lim_in    = {pe_in, 1'b0} - 17'd1;
    for (int i = 0; i < 3; i++) begin
      hiall_in[i] = (cmp_in[i] >= pe_in);
      thr_in[i]   = pe_in - cmp_in[i];
    end
  end

  // 3.1 运行状态和周期边界
  always_comb begin
    bnd    = 1'b0;
    mode_d = mode_q;
    k_d    = k_q;
    if (!en) begin
      mode_d = 1'b0;
      k_d    = 17'd0;
    end else if (!mode_q) begin
      mode_d = 1'b1;
      bnd    = 1'b1;                 // 启动边界
      k_d    = 17'd0;
    end else if (k_q == lim_q) begin
      bnd    = 1'b1;
      k_d    = 17'd0;
    end else begin
      k_d    = k_q + 17'd1;
    end
    hold_d   = estop | (hold_q & ~bnd);
    active_d = mode_d & ~hold_d;
  end

  // 3.2 参考电平：非边界运行路径（只依赖寄存器）
  always_comb begin
    k_inc = k_q + 17'd1;
    t_dn  = lim_q - k_inc;
    t_run = (k_inc < {1'b0, pe_q}) ? k_inc[15:0] : t_dn[15:0];
    for (int i = 0; i < 3; i++) begin
      hi_run[i] = hiall_q[i] | (t_run >= thr_q[i]);
    end
  end

  // 3.2 / 3.3 参考选择和死区
  always_comb begin
    ad_d = bnd ? dead : ad_q;
    for (int i = 0; i < 3; i++) begin
      if (!active_d)
        ref_d[i] = R_OFF;
      else if (bnd)
        ref_d[i] = hiall_in[i] ? R_HI : R_LO;     // K=0, t=0：HI 当且仅当 C >= Pe
      else
        ref_d[i] = hi_run[i] ? R_HI : R_LO;

      if (ref_d[i] == ref_q[i])
        rl_d[i] = (rl_q[i] == 9'd256) ? 9'd256 : rl_q[i] + 9'd1;
      else
        rl_d[i] = 9'd1;

      hc[i] = (ref_d[i] == R_HI) & (ph_q[i] | (rl_d[i] > {1'b0, ad_d}));
      lc[i] = (ref_d[i] == R_LO) & (pl_q[i] | (rl_d[i] > {1'b0, ad_d}));
    end
  end

  // ---------------------------------------------------------------------------------------------
  // 状态更新
  // ---------------------------------------------------------------------------------------------
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      mode_q   <= 1'b0;
      k_q      <= 17'd0;
      ap_q     <= 16'd0;
      pe_q     <= 16'd1;           // 与 ap_q = 0 一致：max(0,1)
      lim_q    <= 17'd1;           // 2*1 - 1
      ad_q     <= 8'd0;
      hold_q   <= 1'b0;
      zero_q   <= 1'b0;
      active_q <= 1'b0;
      for (int i = 0; i < 3; i++) begin
        ac_q[i]    <= 16'd0;
        hiall_q[i] <= 1'b0;         // 与 ac=0、pe=1 一致：0 >= 1 为假
        thr_q[i]   <= 16'd1;        // 1 - 0
        ref_q[i]   <= R_OFF;        // 复位后上一拍的参考视为 OFF
        rl_q[i]    <= 9'd1;
      end
    end else begin
      mode_q   <= mode_d;
      k_q      <= k_d;
      hold_q   <= hold_d;
      zero_q   <= bnd;
      active_q <= active_d;
      if (bnd) begin
        ap_q  <= period;
        pe_q  <= pe_in;
        lim_q <= lim_in;
        ad_q  <= dead;
        for (int i = 0; i < 3; i++) begin
          ac_q[i]    <= cmp_in[i];
          hiall_q[i] <= hiall_in[i];
          thr_q[i]   <= thr_in[i];
        end
      end
      for (int i = 0; i < 3; i++) begin
        ref_q[i] <= ref_d[i];
        rl_q[i]  <= rl_d[i];
      end
    end
  end

  // ---------------------------------------------------------------------------------------------
  // interlock：最后一级。两个 D 端 a&~b 与 b&~a 互斥，同一对的 pwm_h 和 pwm_l 在任何一拍都不可能
  // 同时为 1，与配置、死区逻辑、计数器无关；estop 输入直接门控在这一级。端口直接是这两个寄存器。
  // ---------------------------------------------------------------------------------------------
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      ph_q <= 3'b000;
      pl_q <= 3'b000;
    end else begin
      ph_q <= hc & ~lc & {3{~estop}};   // interlock
      pl_q <= lc & ~hc & {3{~estop}};   // interlock
    end
  end

  assign pwm_h      = ph_q;
  assign pwm_l      = pl_q;
  assign zero       = zero_q;
  assign run        = mode_q;
  assign active     = active_q;
  assign act_period = ap_q;
  assign act_cmp    = {ac_q[2], ac_q[1], ac_q[0]};
  assign act_dead   = ad_q;

endmodule
