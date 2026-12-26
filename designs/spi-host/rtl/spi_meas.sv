// spi_meas - 引脚测量块（订单 20261225-17c2b5，spec/architecture.md 第 5 节，M-1..M-3）
//
// 输入只有 clk、rst_n、sck、cs_n（u_spi 的输出端口）；自己的计数器，不接配置和 u_spi 内部。
// 它看到的是每个寄存器输出在其变化沿之后的那一拍（周期 [t, t+1)），所以所有间隔按“变化沿编号之差”计。
//   act   = cs_n != 4'hF，act_q 为上一拍的 act
//   start = act && !act_q（周期 [e0, e0+1)）；stop = !act && act_q（周期 [e_end, e_end+1)）
//   sedge = act && act_q && sck != sck_q（帧内的 SCK 沿；cs_n 下降那一拍的 sck 变化不算，M-1）
//   tcnt  = 距上一个事件（帧开始或上一个 SCK 沿）的拍数：在事件那一拍之后的沿装 1，此后每沿 +1（16 位饱和），
//           所以在周期 [t, t+1) 里，tcnt = t - 上一事件沿。
//   第 0 个 SCK 沿那一拍：SETUP = tcnt；第 k 个沿（k>=2）：周期 = half_prev + tcnt（T_k - T_{k-2}，同向），
//   更新 PER_MIN/PER_MAX；half_prev <= tcnt。stop 那一拍：HOLD = tcnt（e_end - 最后一个 SCK 沿）。
//   M-3：stop 那一拍结束的沿 e_end+1，把本帧所有值写进 MEAS0/MEAS1，frames + 1。
module spi_meas (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        sck,
  input  logic [3:0]  cs_n,
  output logic [63:0] meas0,      // [15:0] PER_MIN, [31:16] PER_MAX, [47:32] EDGES
  output logic [63:0] meas1,      // [15:0] SETUP, [31:16] HOLD, [35:32] CS_MASK
  output logic [31:0] frames      // MEAS_FRAMES（回绕）
);
  logic        sck_q, act_q;
  logic [15:0] tcnt, half_prev, edges, setup_r, pmin, pmax;
  logic [3:0]  mask;

  wire act   = (cs_n != 4'hF);
  wire start = act && !act_q;
  wire stop  = !act && act_q;
  wire sedge = act && act_q && (sck != sck_q);

  function automatic logic [15:0] sat_inc(input logic [15:0] x);
    sat_inc = (x == 16'hFFFF) ? x : x + 16'd1;
  endfunction
  wire [16:0] per_sum = {1'b0, half_prev} + {1'b0, tcnt};
  wire [15:0] per     = per_sum[16] ? 16'hFFFF : per_sum[15:0];

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      sck_q <= 1'b0; act_q <= 1'b0;
      tcnt <= 16'd0; half_prev <= 16'd0; edges <= 16'd0; setup_r <= 16'd0;
      pmin <= 16'hFFFF; pmax <= 16'd0; mask <= 4'd0;
      meas0 <= 64'd0; meas1 <= 64'd0; frames <= 32'd0;
    end else begin
      sck_q <= sck;
      act_q <= act;
      if (start) begin
        tcnt <= 16'd1; half_prev <= 16'd0; edges <= 16'd0; setup_r <= 16'd0;
        pmin <= 16'hFFFF; pmax <= 16'd0; mask <= ~cs_n;
      end else if (act) begin
        mask <= mask | ~cs_n;
        if (sedge) begin
          edges     <= sat_inc(edges);
          tcnt      <= 16'd1;
          half_prev <= tcnt;
          if (edges == 16'd0) setup_r <= tcnt;
          if (edges >= 16'd2) begin
            if (per < pmin) pmin <= per;
            if (per > pmax) pmax <= per;
          end
        end else begin
          tcnt <= sat_inc(tcnt);
        end
      end
      if (stop) begin
        meas0  <= {16'd0, edges, pmax, pmin};
        meas1  <= {28'd0, mask, tcnt, setup_r};
        frames <= frames + 32'd1;
      end
    end
  end
endmodule
