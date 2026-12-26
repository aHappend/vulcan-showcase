// vulcan_cobs_decoder: frames back from a stream of Consistent Overhead Byte Stuffing (Cheshire and Baker) with a 00h
// delimiter after each frame.
//
//   s_valid, s_ready  the encoded bytes on valid / ready. s_ready = !rst && (!m_valid || m_ready).
//   m_valid, m_ready  the frames' beats on valid / ready, held while m_ready is low: m_data a byte, m_last on a
//                     frame's last beat, m_empty (with m_data 00h) on a last beat that carries no byte (the frame
//                     has none), m_err on the last beat of a frame cut short.
//
// The decoding: after a delimiter (or reset) a byte other than 00h is a code c: c - 1 bytes other than 00h follow
// it, then, if c is below FFh, a 00h of the frame, unless the frame ends there; the next byte is the next code or
// the delimiter. A 00h ends the frame that has begun (a code since the last delimiter); it is an error (m_err) when
// it comes before the c - 1 bytes of its block have; a 00h before any code is skipped. So a frame that ends with a
// block of FFh, with the block 01h after it or without, decodes to the same bytes.
// Timing: each byte taken gives at most one beat, presented from the edge it is taken at. A byte of the frame (a
// block's byte, or the 00h owed after a block, which the next code shows) is held until the next one comes in, and
// the one held is then presented; the delimiter presents the one held with m_last, or an m_empty beat when none is
// held. A frame cut short gives the bytes of it that came.
// Synchronous active-high reset: no frame begun, nothing held, m_valid low.
module vulcan_cobs_decoder (
    input  logic       clk,
    input  logic       rst,
    input  logic       s_valid,
    output logic       s_ready,
    input  logic [7:0] s_data,
    output logic       m_valid,
    input  logic       m_ready,
    output logic [7:0] m_data,
    output logic       m_last,
    output logic       m_empty,
    output logic       m_err
);
    logic [7:0] cnt;            // bytes of the block still to come
    logic       ff;             // the block's code is FFh: no 00h after it
    logic       zp;             // a 00h owed after the block before, unless the frame ends
    logic       infr;           // a frame has begun
    logic       hv;             // a byte held: the frame's latest
    logic [7:0] hd;

    assign s_ready = !rst && (!m_valid || m_ready);
    wire take = s_valid && s_ready;
    wire is_code = s_data != 8'd0 && cnt == 8'd0;
    wire is_byte = s_data != 8'd0 && cnt != 8'd0;
    // a byte of the frame comes in: the owed 00h at a code, or a block's byte
    wire fresh = take && (is_byte || (is_code && zp));
    wire [7:0] fv = is_byte ? s_data : 8'd0;

    always_ff @(posedge clk) begin
        if (rst) begin
            cnt     <= '0;
            ff      <= 1'b0;
            zp      <= 1'b0;
            infr    <= 1'b0;
            hv      <= 1'b0;
            hd      <= '0;
            m_valid <= 1'b0;
            m_data  <= '0;
            m_last  <= 1'b0;
            m_empty <= 1'b0;
            m_err   <= 1'b0;
        end else begin
            if (m_valid && m_ready)
                m_valid <= 1'b0;
            if (fresh) begin
                if (hv) begin
                    m_valid <= 1'b1;
                    m_data  <= hd;
                    m_last  <= 1'b0;
                    m_empty <= 1'b0;
                    m_err   <= 1'b0;
                end
                hv <= 1'b1;
                hd <= fv;
            end
            if (take) begin
                if (s_data == 8'd0) begin
                    if (infr) begin
                        m_valid <= 1'b1;
                        m_data  <= hv ? hd : 8'd0;
                        m_last  <= 1'b1;
                        m_empty <= !hv;
                        m_err   <= cnt != 8'd0;
                        hv      <= 1'b0;
                        infr    <= 1'b0;
                        cnt     <= 8'd0;
                        zp      <= 1'b0;
                    end
                end else if (cnt == 8'd0) begin
                    infr <= 1'b1;
                    cnt  <= s_data - 8'd1;
                    ff   <= s_data == 8'hFF;
                    zp   <= s_data == 8'd1;
                end else begin
                    cnt <= cnt - 8'd1;
                    zp  <= cnt == 8'd1 && !ff;
                end
            end
        end
    end
endmodule
