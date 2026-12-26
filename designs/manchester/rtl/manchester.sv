// manchester: softreg role top (spec/architecture.md §1, §2, §6, §7).  Order 20261226-896c3a.
// Register bus: a read sampled at edge r is answered with reg_rvalid high in the cycle after edge r + 1
// (Lrd = 2): the value is chosen at edge r from the state before r (pops of RX_DATA / RX_LEN take effect at r),
// and the popped RAM word, read at edge r, is merged at edge r + 1.
module manchester (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    // ---------------------------------------------------------------------------------------------- addresses
    localparam logic [17:0] A_ID       = 18'h00000;
    localparam logic [17:0] A_VERSION  = 18'h00001;
    localparam logic [17:0] A_CTRL     = 18'h00020;
    localparam logic [17:0] A_DIV      = 18'h00021;
    localparam logic [17:0] A_TX_DATA  = 18'h00022;
    localparam logic [17:0] A_TX_START = 18'h00023;
    localparam logic [17:0] A_CLEAR    = 18'h00024;
    localparam logic [17:0] A_FLIP0    = 18'h00028;   // .. 0x2F
    localparam logic [17:0] A_STATUS   = 18'h00030;
    localparam logic [17:0] A_TX_LEVEL = 18'h00031;
    localparam logic [17:0] A_RX_DATA  = 18'h00032;
    localparam logic [17:0] A_RX_LEN   = 18'h00033;
    localparam logic [17:0] A_RX_LEVEL = 18'h00034;
    localparam logic [17:0] A_LAST_REJ = 18'h00035;
    localparam logic [17:0] A_TX_DIVA  = 18'h00036;
    localparam logic [17:0] A_CNT0     = 18'h00040;   // .. 0x49

    localparam logic [31:0] ID_VALUE      = 32'h4D41_4E43;
    localparam logic [31:0] VERSION_VALUE = 32'h0000_0002;

    // counter indexes (register 0x40 + k)
    localparam int C_TX_FRAMES = 0, C_RX_FRAMES = 1, C_INVALID = 2, C_START_REJ = 3, C_TX_OVF = 4,
                   C_RX_DROP = 5, C_RXD_UNDER = 6, C_RXL_UNDER = 7, C_RESID = 8, C_RX_BYTES = 9;

    // ---------------------------------------------------------------------------------------------- decode
    wire wr = reg_write;
    wire rd = reg_read;
    wire w_ctrl   = wr && (reg_addr == A_CTRL);
    wire w_div    = wr && (reg_addr == A_DIV);
    wire w_txdata = wr && (reg_addr == A_TX_DATA);
    wire w_start  = wr && (reg_addr == A_TX_START);
    wire w_clear  = wr && (reg_addr == A_CLEAR);
    wire w_flip   = wr && (reg_addr[17:3] == A_FLIP0[17:3]);

    // ---------------------------------------------------------------------------------------------- state
    logic        loopback;
    logic [31:0] div_reg;
    logic [7:0][15:0] fpos, spos;     // FLIP positions, and the snapshot taken at the accepted TX_START
    logic [7:0]       fen,  sen;
    logic        txb;                 // STATUS.TX_BUSY
    logic        tx_go;               // tx_start to u_core (one cycle after the accepted write)
    logic [10:0] tx_len_r;
    logic [15:0] tx_div_act;          // TX_DIV_ACTIVE, u_core tx_div and rx_div
    logic [3:0]  last_rej;
    logic [4:0]  sticky;              // TX_OVF, START_REJ, RX_DROP, RXD_UNDER, RXL_UNDER
    logic [9:0][31:0] cnt;

    // TX FIFO
    logic [9:0]  tx_wp, tx_rp;
    logic [10:0] tx_lvl;
    logic [7:0]  tx_q;
    // RX data FIFO: committed [rx_rp, rx_wc), uncommitted [rx_wc, rx_wc + rx_st)
    logic [9:0]  rx_rp, rx_wc;
    logic [10:0] rx_lvl, rx_st;
    logic        rx_drop;
    logic [7:0]  rx_q;
    // frame record FIFO
    logic [9:0]  rec_wp, rec_rp;
    logic [10:0] rec_lvl;
    logic [13:0] rec_q;

    // ---------------------------------------------------------------------------------------------- u_core
    logic        c_tx_ready, c_tx_pop, c_tx_line, c_tx_active;
    logic [14:0] c_tx_half;
    logic        c_rx_busy, c_rx_byte_valid, c_rx_frame_end;
    logic [7:0]  c_rx_byte;
    logic [1:0]  c_rx_invalid;
    logic [10:0] c_rx_frame_len;
    logic [2:0]  c_rx_frame_resid;
    logic        rx_line;

    // loopback and flip injection (§6)
    logic [7:0] fmatch;
    always_comb begin
        for (int k = 0; k < 8; k++) fmatch[k] = sen[k] && (spos[k] == {1'b0, c_tx_half});
    end
    wire flip = c_tx_active && (|fmatch);
    assign rx_line = loopback ? (c_tx_line ^ flip) : 1'b0;

    manchester_core u_core (
        .clk            (clk),
        .rst_n          (rst_n),
        .tx_start       (tx_go),
        .tx_div         (tx_div_act),
        .tx_len         (tx_len_r),
        .tx_ready       (c_tx_ready),
        .tx_byte        (tx_q),
        .tx_pop         (c_tx_pop),
        .tx_line        (c_tx_line),
        .tx_active      (c_tx_active),
        .tx_half        (c_tx_half),
        .rx_line        (rx_line),
        .rx_div         (tx_div_act),
        .rx_busy        (c_rx_busy),
        .rx_byte_valid  (c_rx_byte_valid),
        .rx_byte        (c_rx_byte),
        .rx_invalid     (c_rx_invalid),
        .rx_frame_end   (c_rx_frame_end),
        .rx_frame_len   (c_rx_frame_len),
        .rx_frame_resid (c_rx_frame_resid)
    );

    // ---------------------------------------------------------------------------------------------- TX_START
    wire [63:0] n64     = reg_wdata;
    wire rej_busy  = txb;
    wire rej_len   = (n64 == 64'd0) || (n64 > 64'd1024);
    wire rej_level = (n64 > {53'd0, tx_lvl});
    wire rej_div   = (div_reg[31:16] != 16'd0) || (div_reg[15:4] == 12'd0);
    wire [3:0] rej = {rej_div, rej_level, rej_len, rej_busy};
    wire start_ok  = w_start && (rej == 4'd0);
    wire start_rej = w_start && (rej != 4'd0);
    wire tx_done   = txb && !tx_go && c_tx_ready;   // tx_ready back to 1 after the idle tail

    // ---------------------------------------------------------------------------------------------- TX FIFO
    wire tx_full  = (tx_lvl == 11'd1024);
    wire tx_push  = w_txdata && !tx_full;
    wire tx_ovf   = w_txdata && tx_full;
    wire tx_flush = w_clear && reg_wdata[1] && !txb;

    mc_sdp_ram #(.W(8), .AW(10)) u_txram (
        .clk(clk), .we(tx_push), .wa(tx_wp), .wd(reg_wdata[7:0]), .ra(tx_rp), .q(tx_q));

    // ---------------------------------------------------------------------------------------------- RX FIFOs
    wire        rx_busy_s  = c_rx_busy;
    wire [11:0] rx_used    = {1'b0, rx_lvl} + {1'b0, rx_st};
    wire        rx_byte_wr = c_rx_byte_valid && !rx_drop && (rx_used != 12'd1024);
    wire        rx_byte_dr = c_rx_byte_valid && !rx_drop && (rx_used == 12'd1024);
    wire        fe_drop    = c_rx_frame_end && (rx_drop || rec_lvl == 11'd1024);
    wire        fe_commit  = c_rx_frame_end && !fe_drop;
    wire        rx_flush   = w_clear && reg_wdata[2] && !rx_busy_s;

    wire        r_rxdata   = rd && (reg_addr == A_RX_DATA);
    wire        r_rxlen    = rd && (reg_addr == A_RX_LEN);
    wire        pop_d      = r_rxdata && (rx_lvl != 11'd0);
    wire        under_d    = r_rxdata && (rx_lvl == 11'd0);
    wire        pop_l      = r_rxlen && (rec_lvl != 11'd0);
    wire        under_l    = r_rxlen && (rec_lvl == 11'd0);

    mc_sdp_ram #(.W(8), .AW(10)) u_rxram (
        .clk(clk), .we(rx_byte_wr), .wa(rx_wc + rx_st[9:0]), .wd(c_rx_byte), .ra(rx_rp), .q(rx_q));
    mc_sdp_ram #(.W(14), .AW(10)) u_recram (
        .clk(clk), .we(fe_commit), .wa(rec_wp), .wd({c_rx_frame_resid, c_rx_frame_len}), .ra(rec_rp),
        .q(rec_q));

    // ---------------------------------------------------------------------------------------------- status
    wire tx_empty = (tx_lvl == 11'd0);
    wire idle     = !txb && !rx_busy_s;
    wire [63:0] status = {51'd0, sticky, idle, loopback, (rec_lvl == 11'd0), (rx_lvl == 11'd0),
                          tx_full, tx_empty, rx_busy_s, txb};

    wire [4:0] sticky_set = {under_l, under_d, fe_drop, start_rej, tx_ovf};
    wire       sticky_clr = w_clear && reg_wdata[0];

    // ---------------------------------------------------------------------------------------------- registers
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            loopback   <= 1'b0;
            div_reg    <= 32'd100;
            fpos       <= '0;
            fen        <= '0;
            spos       <= '0;
            sen        <= '0;
            txb        <= 1'b0;
            tx_go      <= 1'b0;
            tx_len_r   <= '0;
            tx_div_act <= 16'd100;
            last_rej   <= '0;
            sticky     <= '0;
            cnt        <= '0;
            tx_wp      <= '0;
            tx_rp      <= '0;
            tx_lvl     <= '0;
            rx_rp      <= '0;
            rx_wc      <= '0;
            rx_lvl     <= '0;
            rx_st      <= '0;
            rx_drop    <= 1'b0;
            rec_wp     <= '0;
            rec_rp     <= '0;
            rec_lvl    <= '0;
        end else begin
            // plain registers
            if (w_ctrl) loopback <= reg_wdata[0];
            if (w_div)  div_reg  <= reg_wdata[31:0];
            for (int k = 0; k < 8; k++) begin
                if (w_flip && reg_addr[2:0] == 3'(k)) begin
                    fpos[k] <= reg_wdata[15:0];
                    fen[k]  <= reg_wdata[16];
                end
            end

            // TX_START (§7.3) and TX_BUSY (§7.4)
            tx_go <= start_ok;
            if (start_ok) begin
                txb        <= 1'b1;
                tx_len_r   <= n64[10:0];
                tx_div_act <= div_reg[15:0];
                spos       <= fpos;
                sen        <= fen;
            end else if (tx_done) begin
                txb <= 1'b0;
            end
            if (start_rej) last_rej <= rej;

            // TX FIFO
            if (tx_flush) begin
                tx_rp  <= tx_wp;
                tx_lvl <= 11'd0;
            end else begin
                if (tx_push)  tx_wp <= tx_wp + 10'd1;
                if (c_tx_pop) tx_rp <= tx_rp + 10'd1;
                tx_lvl <= tx_lvl + {10'd0, tx_push} - {10'd0, c_tx_pop};
            end

            // RX data: uncommitted area and the commit / drop at frame end (§7.2, §7.2a)
            if (rx_byte_wr) rx_st   <= rx_st + 11'd1;
            if (rx_byte_dr) rx_drop <= 1'b1;
            if (c_rx_frame_end) begin
                rx_st   <= 11'd0;
                rx_drop <= 1'b0;
            end
            if (rx_flush) begin
                rx_rp  <= rx_wc;
                rx_lvl <= 11'd0;
            end else begin
                if (fe_commit) rx_wc <= rx_wc + rx_st[9:0];
                if (pop_d)     rx_rp <= rx_rp + 10'd1;
                rx_lvl <= rx_lvl + (fe_commit ? rx_st : 11'd0) - {10'd0, pop_d};
            end

            // frame records
            if (rx_flush) begin
                rec_rp  <= rec_wp;
                rec_lvl <= 11'd0;
            end else begin
                if (fe_commit) rec_wp <= rec_wp + 10'd1;
                if (pop_l)     rec_rp <= rec_rp + 10'd1;
                rec_lvl <= rec_lvl + {10'd0, fe_commit} - {10'd0, pop_l};
            end

            // sticky bits: the event wins over the clear
            sticky <= (sticky & ~{5{sticky_clr}}) | sticky_set;

            // counters (mod 2^32)
            if (tx_done)        cnt[C_TX_FRAMES] <= cnt[C_TX_FRAMES] + 32'd1;
            if (c_rx_frame_end) cnt[C_RX_FRAMES] <= cnt[C_RX_FRAMES] + 32'd1;
            cnt[C_INVALID] <= cnt[C_INVALID] + {30'd0, c_rx_invalid};
            if (start_rej)      cnt[C_START_REJ] <= cnt[C_START_REJ] + 32'd1;
            if (tx_ovf)         cnt[C_TX_OVF]    <= cnt[C_TX_OVF] + 32'd1;
            if (fe_drop)        cnt[C_RX_DROP]   <= cnt[C_RX_DROP] + 32'd1;
            if (under_d)        cnt[C_RXD_UNDER] <= cnt[C_RXD_UNDER] + 32'd1;
            if (under_l)        cnt[C_RXL_UNDER] <= cnt[C_RXL_UNDER] + 32'd1;
            if (c_rx_frame_end && c_rx_frame_resid != 3'd0)
                                cnt[C_RESID]     <= cnt[C_RESID] + 32'd1;
            if (fe_commit)      cnt[C_RX_BYTES]  <= cnt[C_RX_BYTES] + {21'd0, c_rx_frame_len};
        end
    end

    // ---------------------------------------------------------------------------------------------- read path
    logic [63:0] rmux;
    always_comb begin
        rmux = 64'd0;
        if (reg_addr[17:3] == A_FLIP0[17:3]) begin
            rmux = {47'd0, fen[reg_addr[2:0]], fpos[reg_addr[2:0]]};
        end else if (reg_addr[17:4] == A_CNT0[17:4] && reg_addr[3:0] <= 4'd9) begin
            rmux = {32'd0, cnt[reg_addr[3:0]]};
        end else begin
            case (reg_addr)
                A_ID:       rmux = {32'd0, ID_VALUE};
                A_VERSION:  rmux = {32'd0, VERSION_VALUE};
                A_CTRL:     rmux = {63'd0, loopback};
                A_DIV:      rmux = {32'd0, div_reg};
                A_STATUS:   rmux = status;
                A_TX_LEVEL: rmux = {53'd0, tx_lvl};
                A_RX_LEVEL: rmux = {21'd0, rec_lvl, 21'd0, rx_lvl};
                A_LAST_REJ: rmux = {60'd0, last_rej};
                A_TX_DIVA:  rmux = {48'd0, tx_div_act};
                default:    rmux = 64'd0;
            endcase
        end
    end

    logic        rd1_v, rd1_d, rd1_l;
    logic [63:0] rd1_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rd1_v      <= 1'b0;
            rd1_d      <= 1'b0;
            rd1_l      <= 1'b0;
            rd1_q      <= '0;
            reg_rvalid <= 1'b0;
            reg_rdata  <= '0;
        end else begin
            rd1_v      <= rd;
            rd1_d      <= pop_d;
            rd1_l      <= pop_l;
            rd1_q      <= rmux;
            reg_rvalid <= rd1_v;
            if (rd1_d)      reg_rdata <= {55'd0, 1'b1, rx_q};
            else if (rd1_l) reg_rdata <= {47'd0, 1'b1, 1'b0, rec_q[13:11], 1'b0, rec_q[10:0]};
            else            reg_rdata <= rd1_q;
        end
    end

endmodule
