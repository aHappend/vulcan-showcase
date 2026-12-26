// vulcan_cobs_encoder: Consistent Overhead Byte Stuffing (Cheshire and Baker) of byte frames, each followed by a
// 00h delimiter, so the encoded stream holds no other 00h.
//
//   s_valid, s_ready  a beat of a frame on valid / ready: s_data a byte, or no byte with s_empty high; s_last high
//                     on the frame's last beat (a frame of no bytes is one beat with s_empty and s_last; a beat with
//                     s_empty and not s_last is taken and does nothing).
//   m_valid, m_ready  the encoded bytes on valid / ready, held while m_ready is low.
//
// The encoding: a frame's bytes, with a 00h after them, are cut into blocks, each ending at a 00h or after 254 bytes
// other than 00h. A block of n bytes other than 00h (0 .. 253) that ends at a 00h is sent as the code n + 1 and its
// n bytes (the 00h is not sent); a block of 254 bytes other than 00h as the code FFh and the 254 bytes (no 00h
// follows it in the frame). The frame's last block is the one that ends at the 00h after the frame; then the
// delimiter 00h. So a frame that ends with a 00h, or with a block of 254 bytes, ends with the block 01h.
//
// Timing: a block's bytes other than 00h wait in a ring of 512; its code is queued at the edge that takes the beat
// ending the block (the 00h, the 254th byte, or the frame's last beat), and at a take that ends both a block and the
// frame (a last beat of 00h, or of a block's 254th byte) the frame's last block 01h is queued at the next edge.
// s_ready is high when rst is low, that next edge is not pending (fin), the ring holds fewer than 512 bytes and
// fewer than 3 codes are queued. At each edge at which nothing is presented on m_* or the byte presented is taken,
// the next is presented from that edge on: the next ring byte of the block being sent, else the delimiter after a
// frame's last block, else the next queued code (queued at an earlier edge), whose block is then sent; else
// m_valid is low. A ring byte leaves the ring, and a code the queue, at the edge it is presented at.
// Synchronous active-high reset: no frame, the ring and the queue empty, m_valid low.
module vulcan_cobs_encoder (
    input  logic       clk,
    input  logic       rst,
    input  logic       s_valid,
    output logic       s_ready,
    input  logic [7:0] s_data,
    input  logic       s_last,
    input  logic       s_empty,
    output logic       m_valid,
    input  logic       m_ready,
    output logic [7:0] m_data
);
    // the ring of the blocks' bytes other than 00h
    logic [7:0] ring [512];
    logic [8:0] wp, rp;
    logic [9:0] stored;
    logic [7:0] q;
    logic       we, re;
    always_ff @(posedge clk) begin
        if (we) ring[wp] <= s_data;
        if (re) q <= ring[rp];
    end

    // the queued codes: {the frame's last block, code}
    logic [8:0] cq [4];
    logic [1:0] cq_w, cq_r;
    logic [2:0] cq_n;

    logic [7:0] n;              // bytes other than 00h in the current block
    logic       fin;            // the frame's last block 01h to queue at this edge

    assign s_ready = !rst && !fin && stored != 10'd512 && cq_n < 3'd3;
    wire take = s_valid && s_ready;
    wire byte_in = take && !s_empty;
    assign we = byte_in && s_data != 8'd0;

    logic       push;
    logic [8:0] pv;
    always_comb begin
        push = 1'b0;
        pv   = 9'd0;
        if (fin) begin
            push = 1'b1;
            pv   = {1'b1, 8'h01};
        end else if (take) begin
            if (s_empty) begin
                push = s_last;
                pv   = {1'b1, n + 8'd1};
            end else if (s_data == 8'd0) begin
                push = 1'b1;
                pv   = {1'b0, n + 8'd1};
            end else if (n == 8'd253) begin
                push = 1'b1;
                pv   = {1'b0, 8'hFF};
            end else if (s_last) begin
                push = 1'b1;
                pv   = {1'b1, n + 8'd2};
            end
        end
    end

    // output: the item presented
    logic [7:0] left;           // ring bytes of the block being sent, not yet presented
    logic       dpend;          // the delimiter follows the block being sent
    logic       sel;            // m_data from the ring
    logic [7:0] creg;
    assign m_data = sel ? q : creg;
    wire adv = !m_valid || m_ready;
    wire pop = adv && left == 8'd0 && !dpend && cq_n != 3'd0;
    assign re = adv && left != 8'd0;

    always_ff @(posedge clk) begin
        if (rst) begin
            wp      <= '0;
            rp      <= '0;
            stored  <= '0;
            cq_w    <= '0;
            cq_r    <= '0;
            cq_n    <= '0;
            n       <= '0;
            fin     <= 1'b0;
            left    <= '0;
            dpend   <= 1'b0;
            sel     <= 1'b0;
            creg    <= '0;
            m_valid <= 1'b0;
        end else begin
            // input
            fin <= 1'b0;
            if (we)
                wp <= wp + 9'd1;
            if (byte_in) begin
                if (s_data == 8'd0 || n == 8'd253 || s_last) n <= 8'd0;
                else n <= n + 8'd1;
                if (s_last && (s_data == 8'd0 || n == 8'd253))
                    fin <= 1'b1;
            end else if (take && s_empty && s_last) begin
                n <= 8'd0;
            end
            if (push) begin
                cq[cq_w] <= pv;
                cq_w     <= cq_w + 2'd1;
            end
            if (pop)
                cq_r <= cq_r + 2'd1;
            cq_n <= cq_n + {2'd0, push} - {2'd0, pop};
            stored <= stored + {9'd0, we} - {9'd0, re};
            // output
            if (adv) begin
                if (left != 8'd0) begin
                    rp      <= rp + 9'd1;
                    left    <= left - 8'd1;
                    sel     <= 1'b1;
                    m_valid <= 1'b1;
                end else if (dpend) begin
                    dpend   <= 1'b0;
                    creg    <= 8'd0;
                    sel     <= 1'b0;
                    m_valid <= 1'b1;
                end else if (pop) begin
                    creg    <= cq[cq_r][7:0];
                    left    <= cq[cq_r][7:0] - 8'd1;
                    dpend   <= cq[cq_r][8];
                    sel     <= 1'b0;
                    m_valid <= 1'b1;
                end else begin
                    m_valid <= 1'b0;
                end
            end
        end
    end
endmodule
