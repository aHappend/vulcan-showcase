// base64: RFC 4648 标准字母表的 Base64 编解码单元，softreg shell 的 role。
// 寄存器表、拍级规则见 spec/architecture.md；微结构见 notes/design.md。
module base64 (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        reg_read,
  input  logic        reg_write,
  input  logic [17:0] reg_addr,
  input  logic [63:0] reg_wdata,
  output logic [63:0] reg_rdata,
  output logic        reg_rvalid
);
  // ---------------------------------------------------------------- 常数
  localparam logic [63:0] ID_VALUE   = 64'h0000_0000_4236_3401;
  localparam logic [17:0] A_ID       = 18'h000;
  localparam logic [17:0] A_CONTROL  = 18'h001;
  localparam logic [17:0] A_STATUS   = 18'h002;
  localparam logic [17:0] A_IN_LEN   = 18'h003;
  localparam logic [17:0] A_OUT_LEN  = 18'h004;
  localparam logic [17:0] A_ERR_POS  = 18'h005;
  localparam logic [17:0] A_OP_COUNT = 18'h006;
  localparam logic [8:0]  A_IN_HI    = 9'h002;   // 0x400..0x5FF: reg_addr[17:9] == 2
  localparam logic [8:0]  A_OUT_HI   = 9'h003;   // 0x600..0x7FF: reg_addr[17:9] == 3

  localparam logic [2:0]  E_NONE     = 3'd0;
  localparam logic [2:0]  E_BAD_CHAR = 3'd1;
  localparam logic [2:0]  E_BAD_PAD  = 3'd2;
  localparam logic [2:0]  E_BAD_LEN  = 3'd3;
  localparam logic [2:0]  E_TOO_LONG = 3'd4;

  localparam logic [2:0]  S_IDLE    = 3'd0;
  localparam logic [2:0]  S_ENC_IN  = 3'd1;
  localparam logic [2:0]  S_ENC_OUT = 3'd2;
  localparam logic [2:0]  S_DEC_IN  = 3'd3;
  localparam logic [2:0]  S_DEC_OUT = 3'd4;
  localparam logic [2:0]  S_FIN     = 3'd5;
  localparam logic [2:0]  S_WAIT    = 3'd6;   // 超限拒绝：多等一拍，保证 d >= s+2

  // ---------------------------------------------------------------- 主机可见的寄存器
  logic        busy, done, error;
  logic [2:0]  err_class;
  logic [1:0]  mode;
  logic [63:0] in_len;
  logic [12:0] out_len;    // 最大 4096
  logic [12:0] err_pos;    // 最大 4096
  logic [63:0] op_count;

  // ---------------------------------------------------------------- 引擎状态
  logic [2:0]  st;
  logic [12:0] len;        // 本次操作的输入长度（未超限时 <= 4096）
  logic [12:0] ii;         // 下一个输入字节的位置
  logic [12:0] oo;         // 下一个输出字节的位置（结束时即输出长度）
  logic [23:0] acc;        // 一组的 24 位
  logic [1:0]  cnt;        // 编码：本组已取的字节数
  logic [1:0]  jj;         // 本组正在输出的第几个
  logic [1:0]  nb;         // 编码：本组输入字节数 1..3；解码：本组输出字节数 1..3
  logic [1:0]  npad;       // 解码：本组的 '=' 个数
  logic        prev_eq;    // 解码：上一个字符是 '='
  logic        pad_done;   // 解码：已经过了一个带填充的组
  logic        fin_err;
  logic [2:0]  fin_class;
  logic [12:0] fin_pos;
  logic        qv;         // in_q 有效（启动后的第一拍无效）
  logic [8:0]  q_word;     // in_q 对应的字地址
  logic [63:0] owbuf;      // 正在写的输出字（写合并）

  // ---------------------------------------------------------------- 主机写
  logic wr_ok, start, in_we;
  logic too_long;
  assign wr_ok    = rst_n && reg_write && !busy;
  assign start    = wr_ok && (reg_addr == A_CONTROL) &&
                    ((reg_wdata == 64'd1) || (reg_wdata == 64'd2));
  assign in_we    = wr_ok && (reg_addr[17:9] == A_IN_HI);
  // 64 位无符号比较：编码 > 3072，解码 > 4096
  assign too_long = (|in_len[63:13]) ||
                    ((reg_wdata[1:0] == 2'd1) ? (in_len[12:0] > 13'd3072)
                                              : (in_len[12:0] > 13'd4096));

  // ---------------------------------------------------------------- 输入缓冲
  logic [63:0] in_q;
  base64_sdp_ram #(.AW(9), .DW(64)) u_in_buf (
    .clk   (clk),
    .we    (in_we),
    .waddr (reg_addr[8:0]),
    .wdata (reg_wdata),
    .raddr (ii[11:3]),
    .q     (in_q)
  );

  logic       q_ok;
  logic [7:0] in_byte;
  assign q_ok    = qv && (q_word == ii[11:3]);
  assign in_byte = in_q[{ii[2:0], 3'b000} +: 8];

  // ---------------------------------------------------------------- 字母表
  function automatic logic [7:0] enc_char(input logic [5:0] v);
    logic [7:0] r;
    if (v < 6'd26)      r = 8'h41 + {2'b00, v};
    else if (v < 6'd52) r = 8'h61 + {2'b00, v - 6'd26};
    else if (v < 6'd62) r = 8'h30 + {2'b00, v - 6'd52};
    else if (v == 6'd62) r = 8'h2B;
    else                r = 8'h2F;
    return r;
  endfunction

  logic       c_valid, c_eq;
  logic [5:0] c_val;
  always_comb begin
    c_valid = 1'b1;
    c_eq    = 1'b0;
    c_val   = 6'd0;
    if (in_byte >= 8'h41 && in_byte <= 8'h5A)      c_val = 6'(in_byte - 8'h41);
    else if (in_byte >= 8'h61 && in_byte <= 8'h7A) c_val = 6'(in_byte - 8'h47);
    else if (in_byte >= 8'h30 && in_byte <= 8'h39) c_val = 6'(in_byte + 8'h04);
    else if (in_byte == 8'h2B)                     c_val = 6'd62;
    else if (in_byte == 8'h2F)                     c_val = 6'd63;
    else if (in_byte == 8'h3D)                     begin c_valid = 1'b0; c_eq = 1'b1; end
    else                                           c_valid = 1'b0;
  end

  // ---------------------------------------------------------------- 输出字节（编码字符或解码字节）
  logic        emit;
  logic [7:0]  emit_byte;
  logic [5:0]  enc_sext;
  logic [63:0] merged;
  always_comb begin
    case (jj)
      2'd0:    enc_sext = acc[23:18];
      2'd1:    enc_sext = acc[17:12];
      2'd2:    enc_sext = acc[11:6];
      default: enc_sext = acc[5:0];
    endcase
  end

  always_comb begin
    emit      = 1'b0;
    emit_byte = 8'h00;
    if (st == S_ENC_OUT) begin
      emit      = 1'b1;
      emit_byte = (jj <= nb) ? enc_char(enc_sext) : 8'h3D;
    end else if (st == S_DEC_OUT) begin
      emit = 1'b1;
      case (jj)
        2'd0:    emit_byte = acc[23:16];
        2'd1:    emit_byte = acc[15:8];
        default: emit_byte = acc[7:0];
      endcase
    end
  end

  always_comb begin
    merged = (oo[2:0] == 3'd0) ? 64'd0 : owbuf;
    merged[{oo[2:0], 3'b000} +: 8] = emit_byte;
  end

  // ---------------------------------------------------------------- 输出缓冲
  logic [63:0] out_q;
  base64_sdp_ram #(.AW(9), .DW(64)) u_out_buf (
    .clk   (clk),
    .we    (emit),
    .waddr (oo[11:3]),
    .wdata (merged),
    .raddr (reg_addr[8:0]),
    .q     (out_q)
  );

  // ---------------------------------------------------------------- 状态寄存器和引擎
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      busy      <= 1'b0;
      done      <= 1'b0;
      error     <= 1'b0;
      err_class <= E_NONE;
      mode      <= 2'd0;
      in_len    <= 64'd0;
      out_len   <= 13'd0;
      err_pos   <= 13'd0;
      op_count  <= 64'd0;
      st        <= S_IDLE;
      len       <= 13'd0;
      ii        <= 13'd0;
      oo        <= 13'd0;
      acc       <= 24'd0;
      cnt       <= 2'd0;
      jj        <= 2'd0;
      nb        <= 2'd0;
      npad      <= 2'd0;
      prev_eq   <= 1'b0;
      pad_done  <= 1'b0;
      fin_err   <= 1'b0;
      fin_class <= E_NONE;
      fin_pos   <= 13'd0;
      qv        <= 1'b0;
      q_word    <= 9'd0;
      owbuf     <= 64'd0;
    end else begin
      // in_q 跟踪：RAM 在这一沿采样 ii[11:3]
      qv     <= 1'b1;
      q_word <= ii[11:3];

      if (wr_ok && reg_addr == A_IN_LEN) in_len <= reg_wdata;

      if (emit) begin
        owbuf <= merged;
        oo    <= oo + 13'd1;
      end

      if (start) begin
        busy      <= 1'b1;
        done      <= 1'b0;
        error     <= 1'b0;
        err_class <= E_NONE;
        err_pos   <= 13'd0;
        out_len   <= 13'd0;
        mode      <= reg_wdata[1:0];
        op_count  <= op_count + 64'd1;
        len       <= in_len[12:0];
        ii        <= 13'd0;
        oo        <= 13'd0;
        acc       <= 24'd0;
        cnt       <= 2'd0;
        jj        <= 2'd0;
        npad      <= 2'd0;
        prev_eq   <= 1'b0;
        pad_done  <= 1'b0;
        qv        <= 1'b0;
        if (too_long) begin
          fin_err   <= 1'b1;
          fin_class <= E_TOO_LONG;
          fin_pos   <= 13'd0;
          st        <= S_WAIT;
        end else begin
          fin_err   <= 1'b0;
          fin_class <= E_NONE;
          fin_pos   <= 13'd0;
          st        <= (reg_wdata[1:0] == 2'd1) ? S_ENC_IN : S_DEC_IN;
        end
      end else begin
        case (st)
          // ---------------- 编码：取一组最多 3 个字节
          S_ENC_IN: begin
            if (ii == len) begin
              if (cnt == 2'd0) st <= S_FIN;
              else begin
                nb <= cnt;
                jj <= 2'd0;
                st <= S_ENC_OUT;
              end
            end else if (q_ok) begin
              case (cnt)
                2'd0:    acc[23:16] <= in_byte;
                2'd1:    acc[15:8]  <= in_byte;
                default: acc[7:0]   <= in_byte;
              endcase
              ii <= ii + 13'd1;
              if (cnt == 2'd2) begin
                nb  <= 2'd3;
                jj  <= 2'd0;
                st  <= S_ENC_OUT;
              end else begin
                cnt <= cnt + 2'd1;
              end
            end
          end
          // ---------------- 编码：输出 4 个字符（不足补 '='）
          S_ENC_OUT: begin
            if (jj == 2'd3) begin
              cnt <= 2'd0;
              acc <= 24'd0;
              st  <= S_ENC_IN;
            end else begin
              jj <= jj + 2'd1;
            end
          end
          // ---------------- 解码：逐字符判错并取值（§7 的顺序）
          S_DEC_IN: begin
            if (ii == len) begin
              if (ii[1:0] != 2'd0) begin
                fin_err   <= 1'b1;
                fin_class <= E_BAD_LEN;
                fin_pos   <= ii;
              end
              st <= S_FIN;
            end else if (q_ok) begin
              if (!c_valid && !c_eq) begin
                fin_err   <= 1'b1;
                fin_class <= E_BAD_CHAR;
                fin_pos   <= ii;
                st        <= S_FIN;
              end else if (pad_done ||
                           (c_eq && ii[1:0] <= 2'd1) ||
                           (ii[1:0] == 2'd3 && prev_eq && !c_eq)) begin
                fin_err   <= 1'b1;
                fin_class <= E_BAD_PAD;
                fin_pos   <= ii;
                st        <= S_FIN;
              end else begin
                ii      <= ii + 13'd1;
                prev_eq <= c_eq;
                if (c_eq) npad <= npad + 2'd1;
                else begin
                  case (ii[1:0])
                    2'd0:    acc[23:18] <= c_val;
                    2'd1:    acc[17:12] <= c_val;
                    2'd2:    acc[11:6]  <= c_val;
                    default: acc[5:0]   <= c_val;
                  endcase
                end
                if (ii[1:0] == 2'd3) begin
                  nb <= 2'd3 - npad - {1'b0, c_eq};
                  jj <= 2'd0;
                  st <= S_DEC_OUT;
                end
              end
            end
          end
          // ---------------- 解码：输出 3 - 填充数 个字节
          S_DEC_OUT: begin
            if (jj == nb - 2'd1) begin
              if (npad != 2'd0) pad_done <= 1'b1;
              npad    <= 2'd0;
              prev_eq <= 1'b0;
              acc     <= 24'd0;
              st      <= S_DEC_IN;
            end else begin
              jj <= jj + 2'd1;
            end
          end
          S_WAIT: st <= S_FIN;
          // ---------------- 完成：一起发布结果（沿 d）
          S_FIN: begin
            busy      <= 1'b0;
            done      <= 1'b1;
            error     <= fin_err;
            err_class <= fin_class;
            err_pos   <= fin_pos;
            out_len   <= fin_err ? 13'd0 : oo;
            st        <= S_IDLE;
          end
          default: st <= S_IDLE;
        endcase
      end
    end
  end

  // ---------------------------------------------------------------- 读通路：沿 n 采样，沿 n+1 打进 reg_rdata
  logic        rd_pend;
  logic [17:0] rd_addr_q;
  logic [63:0] status_w;
  logic [63:0] out_mask;
  logic [63:0] rd_mux;
  logic        rvalid_q;

  assign status_w = {54'd0, mode, 1'b0, err_class, 1'b0, error, done, busy};

  // OUT_BUF 第 k 字节在 8w+k < OUT_LEN 时有效（OUT_LEN 是沿 n 更新之后的值）
  logic [9:0] w10;
  assign w10 = {1'b0, rd_addr_q[8:0]};
  always_comb begin
    for (int k = 0; k < 8; k++) begin
      if (w10 < out_len[12:3])       out_mask[8*k +: 8] = 8'hFF;
      else if (w10 == out_len[12:3]) out_mask[8*k +: 8] = (3'(k) < out_len[2:0]) ? 8'hFF : 8'h00;
      else                           out_mask[8*k +: 8] = 8'h00;
    end
  end

  always_comb begin
    rd_mux = 64'd0;
    if (rd_addr_q[17:9] == A_OUT_HI) rd_mux = out_q & out_mask;
    else begin
      case (rd_addr_q)
        A_ID:       rd_mux = ID_VALUE;
        A_STATUS:   rd_mux = status_w;
        A_IN_LEN:   rd_mux = in_len;
        A_OUT_LEN:  rd_mux = {51'd0, out_len};
        A_ERR_POS:  rd_mux = {51'd0, err_pos};
        A_OP_COUNT: rd_mux = op_count;
        default:    rd_mux = 64'd0;
      endcase
    end
  end

  always_ff @(posedge clk) begin
    rd_addr_q <= reg_addr;
    reg_rdata <= rd_mux;
    if (!rst_n) begin
      rd_pend  <= 1'b0;
      rvalid_q <= 1'b0;
    end else begin
      rd_pend  <= reg_read;
      rvalid_q <= rd_pend;
    end
  end

  // 复位沿上不出 reg_rvalid
  assign reg_rvalid = rvalid_q & rst_n;
endmodule
