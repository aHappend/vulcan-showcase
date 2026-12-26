`timescale 1ns/1ps
// Single-bit clock-domain-crossing primitives: a level synchronizer and a pulse synchronizer (toggle handshake).
//
// The first synchronizer stage has no reset: a reset term would put logic between the source flip-flop and the
// first stage, and an SDC set_net_delay bound applies only to a direct net (with a synchronous reset on the first
// stage the constraint finds no net and the crossing goes unconstrained). The first stage resamples its input every
// cycle, so it needs no reset; later stages keep theirs.
// Inputs must come straight from one flip-flop in the source domain.

// A level (or quasi-static bit) into dst_clk.
module vulcan_sync_level #(
    parameter int STAGES = 2  // >= 2
) (
    input  wire dst_clk,
    input  wire dst_rst,
    input  wire async_in,
    output wire sync_out
);
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic sync_s1_q;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic [STAGES-2:0] sync_rest_q;
    always_ff @(posedge dst_clk) sync_s1_q <= async_in;
    always_ff @(posedge dst_clk) begin
        if (dst_rst) sync_rest_q <= '0;
        else if (STAGES > 2) sync_rest_q <= {sync_rest_q[(STAGES > 2 ? STAGES-3 : 0):0], sync_s1_q};
        else sync_rest_q[0] <= sync_s1_q;
    end
    assign sync_out = sync_rest_q[STAGES-2];
endmodule

// A single-cycle pulse in src_clk becomes a single-cycle pulse in dst_clk (toggle handshake). Pulses closer than
// about three dst_clk cycles merge; use async_mailbox or vulcan_async_m20k_fifo when every event counts.
module vulcan_sync_pulse (
    input  wire src_clk,
    input  wire src_rst,
    input  wire src_pulse,
    input  wire dst_clk,
    input  wire dst_rst,
    output wire dst_pulse
);
    (* altera_attribute = "-name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic src_tog_q;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic meta_q;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic sync_q;
    logic prev_q;
    always_ff @(posedge src_clk) begin
        if (src_rst) src_tog_q <= 1'b0;
        else if (src_pulse) src_tog_q <= ~src_tog_q;
    end
    always_ff @(posedge dst_clk) meta_q <= src_tog_q;
    always_ff @(posedge dst_clk) begin
        if (dst_rst) begin
            sync_q <= meta_q;   // follow the source while in reset, so leaving reset never emits a pulse
            prev_q <= meta_q;
        end else begin
            sync_q <= meta_q;
            prev_q <= sync_q;
        end
    end
    assign dst_pulse = sync_q ^ prev_q;
endmodule
