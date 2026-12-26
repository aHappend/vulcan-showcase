// spi_host - softreg shell 上的 SPI 主机控制器（订单 20261225-17c2b5，spec/architecture.md 第 1、6 节，R-1..R-9）
//
// 寄存器（64 位，reg_addr 为 18 位索引，全部译码）：
//   0x00 ID      r   64'h5350_4948_0000_0001
//   0x01 CONFIG  rw  [0] cpol [1] cpha [3:2] len [4] lsb_first [5] path [7:6] cs [15:8] div [23:16] setup [31:24] hold
//                    写：STATUS.busy=0 且 len!=3、setup!=0、hold!=0 时整字生效；忙时忽略并置 ERR[0]；非法时拒绝并置 ERR[1]
//   0x02 TX_DATA w   压入 TX FIFO；满时丢弃并置 ERR[2]；读 0
//   0x03 RX_DATA r   弹出 RX FIFO：{31'0, valid, data}；空时读 0 并置 ERR[3]
//   0x04 STATUS  r   [0] busy [1] tx_empty [2] tx_full [3] rx_empty [4] rx_full [5] core_busy [6] path
//   0x05 ERR     r/w1c [0] cfg_busy [1] cfg_bad [2] tx_overflow [3] rx_underflow
//   0x06 COUNTS  r   [31:0] FRAMES_DONE [63:32] MEAS_FRAMES
//   0x07 MEAS0   r   [15:0] PER_MIN [31:16] PER_MAX [47:32] EDGES
//   0x08 MEAS1   r   [15:0] SETUP [31:16] HOLD [35:32] CS_MASK
//   0x09 LEVELS  r   [4:0] TX 项数 [12:8] RX 项数
//   0x08000..0x0FFFF RX_DATA 别名；0x20000..0x3FFFF WAIT（挂起读，R-7）；其他索引读 0、写忽略
module spi_host (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        reg_read,
  input  logic        reg_write,
  input  logic [17:0] reg_addr,
  input  logic [63:0] reg_wdata,
  output logic [63:0] reg_rdata,
  output logic        reg_rvalid
);
  localparam logic [63:0] ID_VALUE    = 64'h5350_4948_0000_0001;
  localparam logic [31:0] CFG_RESET   = 32'h0101_0000;
  localparam logic [9:0]  WAIT_LIMIT  = 10'd960;

  // ---------------- 配置寄存器
  logic [31:0] cfg;
  wire        c_cpol = cfg[0];
  wire        c_cpha = cfg[1];
  wire [1:0]  c_len  = cfg[3:2];
  wire        c_lsb  = cfg[4];
  wire        c_path = cfg[5];
  wire [1:0]  c_cs   = cfg[7:6];
  wire [7:0]  c_div  = cfg[15:8];
  wire [7:0]  c_set  = cfg[23:16];
  wire [7:0]  c_hold = cfg[31:24];

  // ---------------- 子模块连线
  logic        tx_ready, rx_valid, core_busy;
  logic [31:0] rx_data;
  logic        sck, mosi, miso, slave_miso;
  logic [3:0]  cs_n;
  logic [4:0]  tx_cnt, rx_cnt;
  logic [31:0] tx_head, rx_head;
  logic [63:0] meas0, meas1;
  logic [31:0] meas_frames;

  wire tx_empty = (tx_cnt == 5'd0);
  wire tx_full  = (tx_cnt == 5'd16);
  wire rx_empty = (rx_cnt == 5'd0);
  wire rx_full  = (rx_cnt == 5'd16);
  wire st_busy  = !tx_empty || core_busy;
  wire [63:0] status = {57'd0, c_path, core_busy, rx_full, rx_empty, tx_full, tx_empty, st_busy};

  // ---------------- 总线译码（R-1..R-7）
  logic        wait_pend;
  logic [9:0]  wait_cnt;
  logic        rvalid_q;
  logic [63:0] rdata_q;
  logic [3:0]  err;
  logic [31:0] frames_done;

  wire rd        = reg_read && !wait_pend;          // R-3：WAIT 挂起时的读被忽略
  wire a_id      = (reg_addr == 18'h00000);
  wire a_cfg     = (reg_addr == 18'h00001);
  wire a_tx      = (reg_addr == 18'h00002);
  wire a_rx      = (reg_addr == 18'h00003) || (reg_addr[17:15] == 3'b001);
  wire a_stat    = (reg_addr == 18'h00004);
  wire a_err     = (reg_addr == 18'h00005);
  wire a_cnt     = (reg_addr == 18'h00006);
  wire a_m0      = (reg_addr == 18'h00007);
  wire a_m1      = (reg_addr == 18'h00008);
  wire a_lvl     = (reg_addr == 18'h00009);
  wire a_wait    = reg_addr[17];

  wire wr_cfg    = reg_write && a_cfg;
  wire cfg_ok    = (reg_wdata[3:2] != 2'd3) && (reg_wdata[23:16] != 8'd0) && (reg_wdata[31:24] != 8'd0);
  wire cfg_take  = wr_cfg && !st_busy && cfg_ok;
  wire wr_tx     = reg_write && a_tx;
  wire tx_push   = wr_tx && !tx_full;
  wire wr_err    = reg_write && a_err;
  wire rd_rx     = rd && a_rx;
  wire rx_pop    = rd_rx && !rx_empty;
  wire rx_push   = rx_valid && !rx_full;

  logic [63:0] rmux;
  always_comb begin
    rmux = 64'd0;
    if (a_id)   rmux = ID_VALUE;
    if (a_cfg)  rmux = {32'd0, cfg};
    if (a_rx)   rmux = rx_empty ? 64'd0 : {31'd0, 1'b1, rx_head};
    if (a_stat) rmux = status;
    if (a_err)  rmux = {60'd0, err};
    if (a_cnt)  rmux = {meas_frames, frames_done};
    if (a_m0)   rmux = meas0;
    if (a_m1)   rmux = meas1;
    if (a_lvl)  rmux = {51'd0, rx_cnt, 3'd0, tx_cnt};
    if (a_wait) rmux = status;
  end

  // ERR：先清（写 1 清），再置位（同一沿不会同时出现，置位优先）
  logic [3:0] err_n;
  always_comb begin
    err_n = wr_err ? (err & ~reg_wdata[3:0]) : err;
    if (wr_cfg && st_busy)             err_n[0] = 1'b1;
    if (wr_cfg && !st_busy && !cfg_ok) err_n[1] = 1'b1;
    if (wr_tx && tx_full)              err_n[2] = 1'b1;
    if (rd_rx && rx_empty)             err_n[3] = 1'b1;
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      cfg <= CFG_RESET;
      err <= 4'd0;
      frames_done <= 32'd0;
      wait_pend <= 1'b0; wait_cnt <= 10'd0;
      rvalid_q <= 1'b0; rdata_q <= 64'd0;
    end else begin
      // CONFIG（R-4）
      if (cfg_take) cfg <= reg_wdata[31:0];
      err <= err_n;
      if (rx_valid) frames_done <= frames_done + 32'd1;
      // 读应答（R-1、R-7）
      rvalid_q <= 1'b0;
      rdata_q  <= 64'd0;
      if (wait_pend) begin
        if (!st_busy || wait_cnt == WAIT_LIMIT) begin
          rvalid_q  <= 1'b1;
          rdata_q   <= status;
          wait_pend <= 1'b0;
        end else begin
          wait_cnt <= wait_cnt + 10'd1;
        end
      end else if (rd) begin
        if (a_wait && st_busy) begin
          wait_pend <= 1'b1;
          wait_cnt  <= 10'd1;
        end else begin
          rvalid_q <= 1'b1;
          rdata_q  <= rmux;
        end
      end
    end
  end

  assign reg_rvalid = rvalid_q && rst_n;             // R-2
  assign reg_rdata  = rst_n ? rdata_q : 64'd0;

  // ---------------- FIFO
  spi_fifo u_txf (
    .clk(clk), .rst_n(rst_n), .push(tx_push), .din(reg_wdata[31:0]),
    .pop(tx_ready && !tx_empty), .cnt(tx_cnt), .head(tx_head));

  spi_fifo u_rxf (
    .clk(clk), .rst_n(rst_n), .push(rx_push), .din(rx_data),
    .pop(rx_pop), .cnt(rx_cnt), .head(rx_head));

  // ---------------- SPI 主机核
  spi_core u_spi (
    .clk(clk), .rst_n(rst_n),
    .cfg_cpol(c_cpol), .cfg_cpha(c_cpha), .cfg_len(c_len), .cfg_lsb_first(c_lsb),
    .cfg_div(c_div), .cfg_setup(c_set), .cfg_hold(c_hold), .cfg_cs(c_cs),
    .tx_valid(!tx_empty), .tx_ready(tx_ready), .tx_data(tx_head),
    .rx_ready(!rx_full), .rx_valid(rx_valid), .rx_data(rx_data), .busy(core_busy),
    .sck(sck), .mosi(mosi), .miso(miso), .cs_n(cs_n));

  // 通路选择：回环（path=0）或从机（path=1），组合，在 u_spi 外
  assign miso = c_path ? slave_miso : mosi;

  spi_echo_slave u_slave (
    .clk(clk), .rst_n(rst_n), .sck(sck), .cs_n(cs_n), .mosi(mosi), .miso(slave_miso),
    .cfg_cpol(c_cpol), .cfg_cpha(c_cpha), .cfg_len(c_len), .cfg_lsb_first(c_lsb), .cfg_path(c_path));

  spi_meas u_meas (
    .clk(clk), .rst_n(rst_n), .sck(sck), .cs_n(cs_n),
    .meas0(meas0), .meas1(meas1), .frames(meas_frames));

  /* verilator lint_off UNUSEDSIGNAL */
  wire unused_ok = &{1'b0, reg_wdata[63:32]};   // 64 位写字只用低 32 位
  /* verilator lint_on UNUSEDSIGNAL */
endmodule
