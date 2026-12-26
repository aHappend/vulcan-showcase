`timescale 1ns/1ps
// async_mailbox: one WIDTH-bit word at a time between unrelated clocks, as bundled data with a toggle request and a
// toggle acknowledgment, each through a two-flop synchronizer.
//   Source (src_clk): src_data is captured at a src_clk edge with src_valid && src_ready; the producer holds valid and
//   data until then. src_ready returns once the acknowledgment has passed its two synchronizer stages.
//   Destination (dst_clk): dst_data is delivered at a dst_clk edge with dst_valid && dst_ready; the mailbox holds valid
//   and data until then (data unspecified while valid is low). A word occupies the mailbox from source acceptance to
//   destination acceptance. Neither interface depends combinationally on the other; either clock may pause.
//   Reset: the shared active-low rst_n disables both interfaces at once, without a clock, and discards a word the
//   destination has not accepted; each side releases through its own two-stage reset synchronizer (the source may
//   accept a new word before the destination clock resumes). Both sides must see the same reset event.
//   Integration: the payload bits do not pass through synchronizers. Treat the two stages of req_sync, ack_sync,
//   src_reset_sync and dst_reset_sync as synchronizers; scope asynchronous exceptions to req_toggle -> req_sync[0] and
//   ack_toggle -> ack_sync[0]; give every src_hold -> dst_data bit a maximum delay of about one destination clock
//   period (the capture follows the first possible request sample by two destination cycles).
module async_mailbox #(
    parameter integer WIDTH = 32
) (
    input  logic             rst_n,

    input  logic             src_clk,
    input  logic             src_valid,
    output logic             src_ready,
    input  logic [WIDTH-1:0] src_data,

    input  logic             dst_clk,
    output logic             dst_valid,
    input  logic             dst_ready,
    // dst_data samples src_hold (src_clk) with an enable: a held-word capture, declared by the attribute for a
    // structural CDC check: its enable comes from req_sync, which carries req_toggle from src_clk, and src_hold is held
    // from the req_toggle flip until ack_sync returns (the protocol in the header)
    (* vulcan_cdc_capture = "sync=req_sync; protocol=README.md" *) output logic [WIDTH-1:0] dst_data
);
    // Assert reset without a clock; release independently on each clock.
    (* ASYNC_REG = "TRUE" *) logic [1:0] src_reset_sync, dst_reset_sync;
    logic src_rst_n, dst_rst_n;

    assign src_rst_n = src_reset_sync[1];
    assign dst_rst_n = dst_reset_sync[1];

    always_ff @(posedge src_clk or negedge rst_n) begin
        if (!rst_n) src_reset_sync <= '0;
        else src_reset_sync <= {src_reset_sync[0], 1'b1};
    end

    always_ff @(posedge dst_clk or negedge rst_n) begin
        if (!rst_n) dst_reset_sync <= '0;
        else dst_reset_sync <= {dst_reset_sync[0], 1'b1};
    end

    logic req_toggle, ack_toggle;
    (* ASYNC_REG = "TRUE" *) logic [1:0] req_sync, ack_sync;
    logic [WIDTH-1:0] src_hold;

    assign src_ready = src_rst_n && (req_toggle == ack_sync[1]);

    always_ff @(posedge src_clk or negedge src_rst_n) begin
        if (!src_rst_n) begin
            req_toggle <= 1'b0;
            ack_sync   <= '0;
            src_hold   <= '0;
        end else begin
            ack_sync <= {ack_sync[0], ack_toggle};
            if (src_valid && src_ready) begin
                src_hold   <= src_data;
                req_toggle <= ~req_toggle;
            end
        end
    end

    always_ff @(posedge dst_clk or negedge dst_rst_n) begin
        if (!dst_rst_n) begin
            ack_toggle <= 1'b0;
            req_sync   <= '0;
            dst_valid  <= 1'b0;
            dst_data   <= '0;
        end else begin
            req_sync <= {req_sync[0], req_toggle};
            if (dst_valid) begin
                if (dst_ready) begin
                    ack_toggle <= req_sync[1];
                    dst_valid  <= 1'b0;
                end
            end else if (req_sync[1] != ack_toggle) begin
                // src_hold must arrive before this capture (its maximum delay: see the header).
                dst_data  <= src_hold;
                dst_valid <= 1'b1;
            end
        end
    end
endmodule
