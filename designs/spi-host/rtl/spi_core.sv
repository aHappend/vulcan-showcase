// spi_core - SPI 主机核（订单 20261225-17c2b5，spec/architecture.md 第 2、3 节，P-1..P-10）
//
// 时序（e0 = tx_valid && tx_ready 的沿，D = DIV+1，S = setup，H = hold，N = 8/16/32）：
//   沿 e0          : 锁存 cfg_*；cs_n[cfg_cs] <= 0；sck <= cfg_cpol；mosi <= (CPHA=0) ? 第 0 位 : 0
//   沿 T_k = e0+S+k*D (k=0..2N-1): sck 翻转；
//                    CPHA=0：k 偶数采样 miso，k 奇数且 k!=2N-1 给出下一位；
//                    CPHA=1：k 偶数给出第 k/2 位，k 奇数采样 miso
//   沿 e_end = T_{2N-1}+H : cs_n <= 4'hF，mosi <= 0，rx_valid 为 1 一拍
//   tx_ready = 空闲 && !rx_valid_q && rx_ready（组合），下一帧最早 e_end+2 起始
// 实现：一个 8 位倒计数器 cnt。e0 装 S-1；RUN 态 cnt==0 的沿就是一个 SCK 沿（之后装 DIV）；
// 最后一个 SCK 沿装 H-1 进 HOLD 态，HOLD 态 cnt==0 的沿是 e_end。
// 所有引脚是寄存器输出，rst_n 为低时被组合地压到复位值（P-1）。
module spi_core (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        cfg_cpol,
  input  logic        cfg_cpha,
  input  logic [1:0]  cfg_len,
  input  logic        cfg_lsb_first,
  input  logic [7:0]  cfg_div,
  input  logic [7:0]  cfg_setup,
  input  logic [7:0]  cfg_hold,
  input  logic [1:0]  cfg_cs,
  input  logic        tx_valid,
  output logic        tx_ready,
  input  logic [31:0] tx_data,
  input  logic        rx_ready,
  output logic        rx_valid,
  output logic [31:0] rx_data,
  output logic        busy,
  output logic        sck,
  output logic        mosi,
  input  logic        miso,
  output logic [3:0]  cs_n
);
  localparam logic [1:0] ST_IDLE = 2'd0, ST_RUN = 2'd1, ST_HOLD = 2'd2;

  logic [1:0]  st;
  logic [7:0]  cnt;        // 倒计数：0 的那个沿出事件
  logic [5:0]  ecnt;       // 本帧已出的 SCK 沿数（= 下一个沿的 k）
  logic [7:0]  f_div, f_hold;
  logic        f_cpha, f_lsb;
  logic [1:0]  f_len;
  logic [31:0] tsh;        // 发送移位寄存器，总是从 [31] 移出
  logic [31:0] rsh;        // 接收移位寄存器
  logic        sck_q, mosi_q, rxv_q;
  logic [3:0]  cs_q;       // 高有效的片选状态，cs_n = ~cs_q

  // 发送字对齐：第 j 位位于 tsh_init[31-j]
  function automatic logic [31:0] rev32(input logic [31:0] x);
    for (int i = 0; i < 32; i++) rev32[i] = x[31-i];
  endfunction
  logic [31:0] tsh_init;
  always_comb begin
    if (cfg_lsb_first)       tsh_init = rev32(tx_data);
    else if (cfg_len == 2'd0) tsh_init = {tx_data[7:0], 24'd0};
    else if (cfg_len == 2'd1) tsh_init = {tx_data[15:0], 16'd0};
    else                      tsh_init = tx_data;
  end

  wire        idle   = (st == ST_IDLE);
  wire        start  = tx_valid && tx_ready;
  wire        tick   = (cnt == 8'd0);
  wire [5:0]  e_last = (f_len == 2'd0) ? 6'd15 : (f_len == 2'd1) ? 6'd31 : 6'd63;
  wire        k_odd  = ecnt[0];
  wire        is_last = (ecnt == e_last);
  wire        do_smp = (k_odd == f_cpha);                       // CPHA=0: k 偶；CPHA=1: k 奇
  wire        do_sft = f_cpha ? !k_odd : (k_odd && !is_last);   // 给出下一位的沿

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      st <= ST_IDLE; cnt <= 8'd0; ecnt <= 6'd0;
      f_div <= 8'd0; f_hold <= 8'd0; f_cpha <= 1'b0; f_lsb <= 1'b0; f_len <= 2'd0;
      tsh <= 32'd0; rsh <= 32'd0;
      sck_q <= 1'b0; mosi_q <= 1'b0; rxv_q <= 1'b0; cs_q <= 4'd0;
    end else begin
      rxv_q <= 1'b0;
      case (st)
        ST_IDLE: begin
          sck_q <= cfg_cpol;                       // P-1 / P-2
          if (start) begin                         // 沿 e0
            st     <= ST_RUN;
            cnt    <= cfg_setup - 8'd1;
            ecnt   <= 6'd0;
            f_div  <= cfg_div;
            f_hold <= cfg_hold;
            f_cpha <= cfg_cpha;
            f_lsb  <= cfg_lsb_first;
            f_len  <= cfg_len;
            cs_q   <= 4'd1 << cfg_cs;
            rsh    <= 32'd0;
            if (cfg_cpha) begin
              mosi_q <= 1'b0;
              tsh    <= tsh_init;
            end else begin
              mosi_q <= tsh_init[31];
              tsh    <= {tsh_init[30:0], 1'b0};
            end
          end
        end
        ST_RUN: begin
          if (tick) begin                          // 沿 T_k，k = ecnt
            sck_q <= ~sck_q;
            ecnt  <= ecnt + 6'd1;
            if (do_smp) rsh <= f_lsb ? {miso, rsh[31:1]} : {rsh[30:0], miso};
            if (do_sft) begin
              mosi_q <= tsh[31];
              tsh    <= {tsh[30:0], 1'b0};
            end
            if (is_last) begin
              st  <= ST_HOLD;
              cnt <= f_hold - 8'd1;
            end else begin
              cnt <= f_div;
            end
          end else begin
            cnt <= cnt - 8'd1;
          end
        end
        default: begin                             // ST_HOLD
          if (tick) begin                          // 沿 e_end
            st     <= ST_IDLE;
            cs_q   <= 4'd0;
            mosi_q <= 1'b0;
            rxv_q  <= 1'b1;
          end else begin
            cnt <= cnt - 8'd1;
          end
        end
      endcase
    end
  end

  // 接收字：高位先发时第 j 位已在 rsh[N-1-j]；低位先发时第 j 位在 rsh[32-N+j]
  always_comb begin
    if (!f_lsb)               rx_data = rsh;
    else if (f_len == 2'd0)   rx_data = {24'd0, rsh[31:24]};
    else if (f_len == 2'd1)   rx_data = {16'd0, rsh[31:16]};
    else                      rx_data = rsh;
  end

  assign tx_ready = rst_n && idle && !rxv_q && rx_ready;
  assign rx_valid = rst_n && rxv_q;
  assign busy     = rst_n && (!idle || rxv_q);
  assign sck      = rst_n && sck_q;
  assign mosi     = rst_n && mosi_q;
  assign cs_n     = rst_n ? ~cs_q : 4'hF;
endmodule
