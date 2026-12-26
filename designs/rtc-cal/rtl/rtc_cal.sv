// rtc_cal: real-time calendar clock on the LongsPeak softreg shell.
// Spec: spec/architecture.md. Design note: notes/design.md.
//
// Time is kept as calendar fields (year as an offset 0..99 from 2000). Normal mode
// ticks one second every TICKS_PER_SEC cycles with a field-by-field carry. Test mode
// advances N seconds through a sequential FSM: the current time and the alarm are
// turned into second indices modulo C = 3,155,760,000 (100 years), S' = (S+N) mod C,
// and S' is turned back into fields by restoring division (fixed latency L = 43).
// The weekday is a combinational function of the stored date.

module rtc_cal #(
    parameter int TICKS_PER_SEC = 100_000_000
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    // ------------------------------------------------------------------
    // Constants
    // ------------------------------------------------------------------
    localparam logic [63:0] ID_VALUE = 64'h5254_435F_4341_4C31;  // "RTC_CAL1"
    localparam logic [32:0] C_SEC    = 33'd3_155_760_000;         // 36,525 days
    localparam int          CW       = (TICKS_PER_SEC > 2) ? $clog2(TICKS_PER_SEC) : 1;
    localparam logic [CW-1:0] TICK_LAST = CW'(TICKS_PER_SEC - 1);

    localparam logic [17:0] A_ID     = 18'd0;
    localparam logic [17:0] A_TIME   = 18'd1;
    localparam logic [17:0] A_SET    = 18'd2;
    localparam logic [17:0] A_ALARM  = 18'd3;
    localparam logic [17:0] A_CTRL   = 18'd4;
    localparam logic [17:0] A_ADVN   = 18'd5;
    localparam logic [17:0] A_STATUS = 18'd6;
    localparam logic [17:0] A_ADVCYC = 18'd7;

    // ------------------------------------------------------------------
    // Calendar helper functions (inputs assumed valid where noted)
    // ------------------------------------------------------------------

    // days in month m (1..12); leap: February has 29
    function automatic logic [4:0] dim(input logic [3:0] m, input logic leap);
        case (m)
            4'd2:                      dim = leap ? 5'd29 : 5'd28;
            4'd4, 4'd6, 4'd9, 4'd11:   dim = 5'd30;
            default:                   dim = 5'd31;
        endcase
    endfunction

    // days before month m in a year (non-leap); leap adjustment applied by caller
    function automatic logic [8:0] cum_days(input logic [3:0] m);
        case (m)
            4'd1:    cum_days = 9'd0;
            4'd2:    cum_days = 9'd31;
            4'd3:    cum_days = 9'd59;
            4'd4:    cum_days = 9'd90;
            4'd5:    cum_days = 9'd120;
            4'd6:    cum_days = 9'd151;
            4'd7:    cum_days = 9'd181;
            4'd8:    cum_days = 9'd212;
            4'd9:    cum_days = 9'd243;
            4'd10:   cum_days = 9'd273;
            4'd11:   cum_days = 9'd304;
            4'd12:   cum_days = 9'd334;
            default: cum_days = 9'd0;
        endcase
    endfunction

    // the same table modulo 7
    function automatic logic [2:0] cum_mod7(input logic [3:0] m);
        case (m)
            4'd1:    cum_mod7 = 3'd0;
            4'd2:    cum_mod7 = 3'd3;
            4'd3:    cum_mod7 = 3'd3;
            4'd4:    cum_mod7 = 3'd6;
            4'd5:    cum_mod7 = 3'd1;
            4'd6:    cum_mod7 = 3'd4;
            4'd7:    cum_mod7 = 3'd6;
            4'd8:    cum_mod7 = 3'd2;
            4'd9:    cum_mod7 = 3'd5;
            4'd10:   cum_mod7 = 3'd0;
            4'd11:   cum_mod7 = 3'd3;
            4'd12:   cum_mod7 = 3'd5;
            default: cum_mod7 = 3'd0;
        endcase
    endfunction

    // day number since 2000-01-01 (0..36524) of a valid date; yk = year - 2000
    function automatic logic [15:0] day_number(input logic [6:0] yk, input logic [3:0] m,
                                               input logic [4:0] d);
        logic [15:0] base;
        logic [15:0] yoff;
        logic [15:0] cm;
        logic        leap;
        leap = (yk[1:0] == 2'd0);
        base = 16'(yk[6:2]) * 16'd1461;
        case (yk[1:0])
            2'd0:    yoff = 16'd0;
            2'd1:    yoff = 16'd366;
            2'd2:    yoff = 16'd731;
            default: yoff = 16'd1096;
        endcase
        cm = 16'(cum_days(m)) + ((leap && (m > 4'd2)) ? 16'd1 : 16'd0);
        day_number = base + yoff + cm + 16'(d) - 16'd1;
    endfunction

    // weekday (0 Monday .. 6 Sunday) of a valid date: (day_number + 5) mod 7,
    // computed from residues: 1461 = 5, 366 = 2, 731 = 3, 1096 = 4 (mod 7)
    function automatic logic [2:0] weekday(input logic [6:0] yk, input logic [3:0] m,
                                           input logic [4:0] d);
        logic [7:0] s;
        logic [7:0] yoff;
        logic       leap;
        leap = (yk[1:0] == 2'd0);
        case (yk[1:0])
            2'd0:    yoff = 8'd0;
            2'd1:    yoff = 8'd2;
            2'd2:    yoff = 8'd3;
            default: yoff = 8'd4;
        endcase
        s = 8'(yk[6:2]) * 8'd5 + yoff + 8'(cum_mod7(m))
          + ((leap && (m > 4'd2)) ? 8'd1 : 8'd0) + 8'(d) + 8'd4;  // (d - 1) + 5
        weekday = 3'(s % 8'd7);
    endfunction

    // seconds of the day of valid h:m:s (0..86399)
    function automatic logic [16:0] sec_of_day(input logic [4:0] h, input logic [5:0] mi,
                                               input logic [5:0] s);
        sec_of_day = 17'(h) * 17'd3600 + 17'(mi) * 17'd60 + 17'(s);
    endfunction

    // legality of a packed TIMEFMT word (weekday bits and [63:59] ignored)
    function automatic logic time_valid(input logic [55:0] w);
        logic [7:0]  s;
        logic [7:0]  mi;
        logic [7:0]  h;
        logic [7:0]  d;
        logic [7:0]  m;
        logic [15:0] y;
        logic        leap;
        logic        ok;
        s  = w[7:0];
        mi = w[15:8];
        h  = w[23:16];
        d  = w[31:24];
        m  = w[39:32];
        y  = w[55:40];
        leap = (y[1:0] == 2'd0);  // 2000..2099: divisible by 4
        ok = (s <= 8'd59) && (mi <= 8'd59) && (h <= 8'd23)
          && (y >= 16'd2000) && (y <= 16'd2099)
          && (m >= 8'd1) && (m <= 8'd12)
          && (d >= 8'd1);
        if (ok) ok = ({3'b000, d[4:0]} == d) && (d[4:0] <= dim(m[3:0], leap));
        time_valid = ok;
    endfunction

    // ------------------------------------------------------------------
    // State
    // ------------------------------------------------------------------
    // current time
    logic [5:0] t_sec, t_min;
    logic [4:0] t_hour, t_day;
    logic [3:0] t_mon;
    logic [6:0] t_yk;
    // alarm
    logic [5:0] a_sec, a_min;
    logic [4:0] a_hour, a_day;
    logic [3:0] a_mon;
    logic [6:0] a_yk;

    logic          mode_q;      // 0 normal, 1 test
    logic          alarm_q;     // STATUS.ALARM
    logic          err_q;       // STATUS.ERR
    logic          busy_q;      // STATUS.BUSY
    logic [9:0]    advcyc_q;    // ADV_CYCLES
    logic [9:0]    cyc_q;       // edges since the ADV_N edge
    logic [CW-1:0] tick_cnt;    // second divider

    logic          rvalid_q;
    logic [63:0]   rdata_q;
    logic          pend_q;      // a read waiting for the advance to end
    logic [17:0]   pend_addr;

    // ------------------------------------------------------------------
    // Combinational views
    // ------------------------------------------------------------------
    logic [2:0]  t_wday;
    logic [15:0] t_year, a_year;
    assign t_wday = weekday(t_yk, t_mon, t_day);
    assign t_year = 16'd2000 + 16'(t_yk);
    assign a_year = 16'd2000 + 16'(a_yk);

    logic [63:0] time_word, alarm_word;
    assign time_word  = {5'd0, t_wday, t_year, 4'd0, t_mon, 3'd0, t_day, 3'd0, t_hour,
                         2'd0, t_min, 2'd0, t_sec};
    assign alarm_word = {5'd0, 3'd0, a_year, 4'd0, a_mon, 3'd0, a_day, 3'd0, a_hour,
                         2'd0, a_min, 2'd0, a_sec};

    function automatic logic [63:0] read_mux(input logic [17:0] a, input logic [63:0] tw,
                                             input logic [63:0] aw, input logic md,
                                             input logic bz, input logic er, input logic al,
                                             input logic [9:0] cyc);
        case (a)
            A_ID:     read_mux = ID_VALUE;
            A_TIME:   read_mux = tw;
            A_ALARM:  read_mux = aw;
            A_CTRL:   read_mux = {63'd0, md};
            A_STATUS: read_mux = {60'd0, md, bz, er, al};
            A_ADVCYC: read_mux = {54'd0, cyc};
            default:  read_mux = 64'd0;  // SET_TIME, ADV_N, unmapped
        endcase
    endfunction

    // next second of the current time (normal tick)
    logic        t_leap;
    logic [5:0]  n_sec, n_min;
    logic [4:0]  n_hour, n_day;
    logic [3:0]  n_mon;
    logic [6:0]  n_yk;
    always_comb begin
        t_leap = (t_yk[1:0] == 2'd0);
        n_sec = t_sec; n_min = t_min; n_hour = t_hour;
        n_day = t_day; n_mon = t_mon; n_yk = t_yk;
        if (t_sec != 6'd59) begin
            n_sec = t_sec + 6'd1;
        end else begin
            n_sec = 6'd0;
            if (t_min != 6'd59) begin
                n_min = t_min + 6'd1;
            end else begin
                n_min = 6'd0;
                if (t_hour != 5'd23) begin
                    n_hour = t_hour + 5'd1;
                end else begin
                    n_hour = 5'd0;
                    if (t_day != dim(t_mon, t_leap)) begin
                        n_day = t_day + 5'd1;
                    end else begin
                        n_day = 5'd1;
                        if (t_mon != 4'd12) begin
                            n_mon = t_mon + 4'd1;
                        end else begin
                            n_mon = 4'd1;
                            n_yk  = (t_yk == 7'd99) ? 7'd0 : t_yk + 7'd1;
                        end
                    end
                end
            end
        end
    end

    logic n_eq_alarm;
    assign n_eq_alarm = (n_sec == a_sec) && (n_min == a_min) && (n_hour == a_hour)
                     && (n_day == a_day) && (n_mon == a_mon) && (n_yk == a_yk);

    // ------------------------------------------------------------------
    // Access decode (sampled at this edge; busy is the value before it)
    // ------------------------------------------------------------------
    logic wr_set, wr_alarm, wr_ctrl, wr_advn, wr_status, wdata_valid;
    assign wdata_valid = time_valid(reg_wdata[55:0]);
    assign wr_set    = reg_write && (reg_addr == A_SET);
    assign wr_alarm  = reg_write && (reg_addr == A_ALARM);
    assign wr_ctrl   = reg_write && (reg_addr == A_CTRL);
    assign wr_advn   = reg_write && (reg_addr == A_ADVN);
    assign wr_status = reg_write && (reg_addr == A_STATUS);

    // accepted (not busy) writes
    logic set_ok, alarm_ok, adv_start, ctrl_to_test, ctrl_to_normal;
    assign set_ok         = !busy_q && wr_set && wdata_valid;
    assign alarm_ok       = !busy_q && wr_alarm && wdata_valid;
    assign adv_start      = !busy_q && wr_advn && mode_q;
    assign ctrl_to_test   = !busy_q && wr_ctrl && reg_wdata[0] && !mode_q;
    assign ctrl_to_normal = !busy_q && wr_ctrl && !reg_wdata[0] && mode_q;

    logic err_event;
    assign err_event = (busy_q && (wr_set || wr_alarm || wr_ctrl || wr_advn))
                    || (!busy_q && (wr_set || wr_alarm) && !wdata_valid)
                    || (!busy_q && wr_advn && !mode_q);

    // normal-mode tick at this edge
    logic tick;
    assign tick = !mode_q && (tick_cnt == TICK_LAST) && !set_ok && !ctrl_to_test;

    // ------------------------------------------------------------------
    // Advance FSM
    // ------------------------------------------------------------------
    typedef enum logic [3:0] {
        S_IDLE, S_C1, S_C2, S_C3, S_C4, S_C5,
        S_DIV0, S_SET1, S_DIV1, S_SET2, S_DIV2, S_SET3, S_DIV3,
        S_YEAR, S_MONTH, S_FIN
    } adv_state_t;

    adv_state_t  st;
    logic [31:0] n_q;           // N
    logic [15:0] dt_q, da_q;    // day numbers of time and alarm
    logic [16:0] sodt_q, soda_q;
    logic [31:0] st_q, sa_q;    // second indices
    logic [32:0] sum_q;         // S + N, then reduced
    logic [32:0] diff_q;        // A - S, then mod C
    logic        ge_c_q;        // N >= C
    logic        hit_q;         // alarm passed during the advance
    logic [31:0] rem_q, dsh_q;  // restoring divider
    logic [15:0] quo_q;
    logic [3:0]  dcnt_q;
    logic [15:0] days_q;
    logic [4:0]  r_hour;
    logic [5:0]  r_min, r_sec;
    logic [6:0]  r_yk;
    logic [8:0]  r_doy;
    logic        r_leap;
    logic [3:0]  r_mon;
    logic [4:0]  r_day;

    // divider step
    logic        div_ge;
    assign div_ge = (rem_q >= dsh_q);

    // year within a 4-year block (every block of 2000..2099 starts with a leap year)
    logic [10:0] r4;
    assign r4 = rem_q[10:0];

    // month search from the day of the year
    logic [3:0] mon_c;
    logic [8:0] cum_c;
    always_comb begin
        mon_c = 4'd1;
        cum_c = 9'd0;
        for (int k = 2; k <= 12; k++) begin
            if (r_doy >= cum_days(4'(k)) + ((r_leap && k > 2) ? 9'd1 : 9'd0)) begin
                mon_c = 4'(k);
                cum_c = cum_days(4'(k)) + ((r_leap && k > 2) ? 9'd1 : 9'd0);
            end
        end
    end
    logic [8:0] day_c;
    assign day_c = r_doy - cum_c + 9'd1;

    // ------------------------------------------------------------------
    // Sequential logic
    // ------------------------------------------------------------------
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            t_sec <= '0; t_min <= '0; t_hour <= '0; t_day <= 5'd1; t_mon <= 4'd1; t_yk <= '0;
            a_sec <= '0; a_min <= '0; a_hour <= '0; a_day <= 5'd1; a_mon <= 4'd1; a_yk <= '0;
            mode_q   <= 1'b0;
            alarm_q  <= 1'b0;
            err_q    <= 1'b0;
            busy_q   <= 1'b0;
            advcyc_q <= '0;
            tick_cnt <= '0;
            rvalid_q <= 1'b0;
            rdata_q  <= '0;
            pend_q   <= 1'b0;
            pend_addr <= '0;
            st       <= S_IDLE;
            n_q <= '0; dt_q <= '0; da_q <= '0; sodt_q <= '0; soda_q <= '0;
            st_q <= '0; sa_q <= '0; sum_q <= '0; diff_q <= '0; ge_c_q <= 1'b0; hit_q <= 1'b0;
            rem_q <= '0; dsh_q <= '0; quo_q <= '0; dcnt_q <= '0; days_q <= '0;
            r_hour <= '0; r_min <= '0; r_sec <= '0; r_yk <= '0; r_doy <= '0; r_leap <= 1'b0;
            r_mon <= 4'd1; r_day <= 5'd1;
        end else begin
            // ---------------- register reads ----------------
            rvalid_q <= 1'b0;
            if (pend_q && !busy_q) begin
                // the advance ended at an earlier edge: answer with the values after it
                rvalid_q <= 1'b1;
                rdata_q  <= read_mux(pend_addr, time_word, alarm_word, mode_q, busy_q, err_q,
                                     alarm_q, advcyc_q);
                pend_q   <= 1'b0;
                if (reg_read) begin  // never sent by the shell; kept, not lost
                    pend_q    <= 1'b1;
                    pend_addr <= reg_addr;
                end
            end else if (reg_read) begin
                if (busy_q && (reg_addr != A_STATUS)) begin
                    pend_q    <= 1'b1;
                    pend_addr <= reg_addr;
                end else begin
                    rvalid_q <= 1'b1;
                    rdata_q  <= read_mux(reg_addr, time_word, alarm_word, mode_q, busy_q, err_q,
                                         alarm_q, advcyc_q);
                end
            end

            // ---------------- mode ----------------
            if (ctrl_to_test)   mode_q <= 1'b1;
            if (ctrl_to_normal) mode_q <= 1'b0;

            // ---------------- second divider ----------------
            if (set_ok || ctrl_to_normal || mode_q || ctrl_to_test) begin
                tick_cnt <= '0;
            end else if (tick_cnt == TICK_LAST) begin
                tick_cnt <= '0;
            end else begin
                tick_cnt <= tick_cnt + 1'b1;
            end

            // ---------------- time ----------------
            if (set_ok) begin
                t_sec  <= reg_wdata[5:0];
                t_min  <= reg_wdata[13:8];
                t_hour <= reg_wdata[20:16];
                t_day  <= reg_wdata[28:24];
                t_mon  <= reg_wdata[35:32];
                t_yk   <= 7'(reg_wdata[55:40] - 16'd2000);
            end else if (tick) begin
                t_sec <= n_sec; t_min <= n_min; t_hour <= n_hour;
                t_day <= n_day; t_mon <= n_mon; t_yk <= n_yk;
            end else if (st == S_FIN) begin
                t_sec <= r_sec; t_min <= r_min; t_hour <= r_hour;
                t_day <= r_day; t_mon <= r_mon; t_yk <= r_yk;
            end

            // ---------------- alarm time ----------------
            if (alarm_ok) begin
                a_sec  <= reg_wdata[5:0];
                a_min  <= reg_wdata[13:8];
                a_hour <= reg_wdata[20:16];
                a_day  <= reg_wdata[28:24];
                a_mon  <= reg_wdata[35:32];
                a_yk   <= 7'(reg_wdata[55:40] - 16'd2000);
            end

            // ---------------- STATUS flags (set wins over clear) ----------------
            if ((tick && n_eq_alarm) || (st == S_FIN && hit_q)) begin
                alarm_q <= 1'b1;
            end else if (wr_status && reg_wdata[0]) begin
                alarm_q <= 1'b0;
            end
            if (err_event) begin
                err_q <= 1'b1;
            end else if (wr_status && reg_wdata[1]) begin
                err_q <= 1'b0;
            end

            // ---------------- advance FSM ----------------
            case (st)
                S_IDLE: begin
                    if (adv_start) begin
                        busy_q <= 1'b1;
                        n_q    <= reg_wdata[31:0];
                        st     <= S_C1;
                    end
                end
                S_C1: begin
                    dt_q   <= day_number(t_yk, t_mon, t_day);
                    da_q   <= day_number(a_yk, a_mon, a_day);
                    sodt_q <= sec_of_day(t_hour, t_min, t_sec);
                    soda_q <= sec_of_day(a_hour, a_min, a_sec);
                    st     <= S_C2;
                end
                S_C2: begin
                    st_q <= 32'(dt_q) * 32'd86400 + 32'(sodt_q);
                    sa_q <= 32'(da_q) * 32'd86400 + 32'(soda_q);
                    st   <= S_C3;
                end
                S_C3: begin
                    sum_q  <= {1'b0, st_q} + {1'b0, n_q};
                    diff_q <= {1'b0, sa_q} - {1'b0, st_q};
                    ge_c_q <= ({1'b0, n_q} >= C_SEC);
                    st     <= S_C4;
                end
                S_C4: begin
                    if (sum_q >= C_SEC) sum_q <= sum_q - C_SEC;
                    if (diff_q[32])     diff_q <= diff_q + C_SEC;
                    st <= S_C5;
                end
                S_C5: begin
                    // second reduction straight into the divider: S' / 86400
                    rem_q  <= (sum_q >= C_SEC) ? 32'(sum_q - C_SEC) : sum_q[31:0];
                    dsh_q  <= 32'd86400 << 15;
                    quo_q  <= '0;
                    dcnt_q <= 4'd15;
                    hit_q  <= ge_c_q || ((diff_q[31:0] != 32'd0) && (diff_q[31:0] <= n_q));
                    st     <= S_DIV0;
                end
                S_DIV0, S_DIV1, S_DIV2, S_DIV3: begin
                    if (div_ge) rem_q <= rem_q - dsh_q;
                    quo_q  <= {quo_q[14:0], div_ge};
                    dsh_q  <= dsh_q >> 1;
                    dcnt_q <= dcnt_q - 4'd1;
                    if (dcnt_q == 4'd0) begin
                        case (st)
                            S_DIV0:  st <= S_SET1;
                            S_DIV1:  st <= S_SET2;
                            S_DIV2:  st <= S_SET3;
                            default: st <= S_YEAR;
                        endcase
                    end
                end
                S_SET1: begin  // days = S' / 86400; remainder: second of the day
                    days_q <= quo_q;
                    dsh_q  <= 32'd3600 << 4;
                    quo_q  <= '0;
                    dcnt_q <= 4'd4;
                    st     <= S_DIV1;
                end
                S_SET2: begin  // hour = sod / 3600
                    r_hour <= quo_q[4:0];
                    dsh_q  <= 32'd60 << 5;
                    quo_q  <= '0;
                    dcnt_q <= 4'd5;
                    st     <= S_DIV2;
                end
                S_SET3: begin  // minute = rem / 60, second = rem
                    r_min  <= quo_q[5:0];
                    r_sec  <= rem_q[5:0];
                    rem_q  <= 32'(days_q);
                    dsh_q  <= 32'd1461 << 4;
                    quo_q  <= '0;
                    dcnt_q <= 4'd4;
                    st     <= S_DIV3;
                end
                S_YEAR: begin  // quo = 4-year blocks, r4 = day within the block
                    if (r4 < 11'd366) begin
                        r_yk <= 7'({quo_q[4:0], 2'd0});
                        r_doy <= r4[8:0];
                        r_leap <= 1'b1;
                    end else if (r4 < 11'd731) begin
                        r_yk <= 7'({quo_q[4:0], 2'd1});
                        r_doy <= 9'(r4 - 11'd366);
                        r_leap <= 1'b0;
                    end else if (r4 < 11'd1096) begin
                        r_yk <= 7'({quo_q[4:0], 2'd2});
                        r_doy <= 9'(r4 - 11'd731);
                        r_leap <= 1'b0;
                    end else begin
                        r_yk <= 7'({quo_q[4:0], 2'd3});
                        r_doy <= 9'(r4 - 11'd1096);
                        r_leap <= 1'b0;
                    end
                    st <= S_MONTH;
                end
                S_MONTH: begin
                    r_mon <= mon_c;
                    r_day <= day_c[4:0];
                    st    <= S_FIN;
                end
                S_FIN: begin  // edge D: results visible after it
                    busy_q <= 1'b0;
                    st     <= S_IDLE;
                end
                default: st <= S_IDLE;
            endcase

            // ADV_CYCLES: edges from the ADV_N edge E to the end edge D (L)
            if (st == S_FIN) advcyc_q <= cyc_q + 10'd1;
        end
    end

    // cycle counter of the advance (edges since E)
    always_ff @(posedge clk) begin
        if (!rst_n || adv_start) cyc_q <= '0;
        else if (busy_q)         cyc_q <= cyc_q + 10'd1;
    end

    assign reg_rvalid = rvalid_q & rst_n;
    assign reg_rdata  = rdata_q;

    // unused bits of the write data (fields are checked whole by time_valid)
    logic unused_ok;
    assign unused_ok = ^{reg_wdata[63:56], day_c[8:5], 1'b0};

endmodule
