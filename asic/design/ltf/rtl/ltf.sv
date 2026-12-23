// LTF Stage
// Finds the L-LTF in the derotated IQ stream after the STF stage reports a packet.
//
//   ltf_ccf  : cross-correlates the stream with the known LTF symbol, flags peaks (above_o)
//   ltf_samp : after stf_det_i, looks for an LTS0 peak followed by an LTS1 peak 64 (+/-1) later
//
// Sample indices (lts0_end_o / lts1_end_o) count ccf metric outputs, i.e. derotated input samples.

`timescale 1ns/1ps
`default_nettype none

module ltf (
    input wire clk_i,
    input wire rstn_i,

    // Derotated IQ stream from cfo_coarse
    input wire signed [15:0] I_i,
    input wire signed [15:0] Q_i,
    input wire               IQ_valid_i,

    // Packet found pulse from stf_det (stf_fsm FOUND)
    input wire               stf_det_i,

    // LTF search result (1-cycle pulses) and peak sample indices
    output wire              ltf_found_o,
    output wire              ltf_miss_o,
    output wire       [15:0] lts0_end_o,
    output wire       [15:0] lts1_end_o
);

    logic signed [22:0] ccf_re, ccf_im;
    logic               ccf_valid;
    logic        [46:0] ccf_mag_sq;
    logic        [38:0] ccf_energy;
    logic               ccf_above;
    logic               ccf_metric_valid;

/// Cross Correlator
    ltf_ccf I_ltf_ccf (
        .clk_i          ( clk_i            ),
        .rstn_i         ( rstn_i           ),
        .I_i            ( I_i              ),
        .Q_i            ( Q_i              ),
        .IQ_valid_i     ( IQ_valid_i       ),
        .ccf_re_o       ( ccf_re           ),
        .ccf_im_o       ( ccf_im           ),
        .ccf_valid_o    ( ccf_valid        ),
        .mag_sq_o       ( ccf_mag_sq       ),
        .energy_o       ( ccf_energy       ),
        .above_o        ( ccf_above        ),
        .metric_valid_o ( ccf_metric_valid )
    );

/// LTS0 / LTS1 Pair Finder
    ltf_samp I_ltf_samp (
        .clk_i              ( clk_i            ),
        .rstn_i             ( rstn_i           ),
        .stf_det_i          ( stf_det_i        ),
        .ccf_metric_valid_i ( ccf_metric_valid ),
        .ccf_above_i        ( ccf_above        ),
        .ltf_found_o        ( ltf_found_o      ),
        .ltf_miss_o         ( ltf_miss_o       ),
        .lts0_end_o         ( lts0_end_o       ),
        .lts1_end_o         ( lts1_end_o       )
    );

endmodule : ltf

`default_nettype wire
