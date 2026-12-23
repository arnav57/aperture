/// Schmidl-Cox style autocorrelator

`timescale 1ns/1ps
`default_nettype none

module stf_det (
    input wire clk_i,
    input wire rstn_i,

    // Aligned IQ Stream
    input wire signed [15:0] I_i,
    input wire signed [15:0] Q_i,
    input wire               IQ_valid_i,

    // Outputs of ACF and validity
    output wire signed [35:0] acf_re_o,
    output wire signed [35:0] acf_im_o,
    output wire               acf_valid_o,

    // LTF stage handshake
    input wire ltf_found_i,
    input wire ltf_miss_i,

    // STF Detect Flag
    output wire stf_det_o
);

///////////////////////////////////////////////////////
/// This blocks job is to detect the OFDM packets STF,
///
/// This algorithm requires three things to work
///    1. Autocorrelator with lag of 16
///    2. Current Signal Energy
///    3. A Decision Metric based on (1) and (2)
///////////////////////////////////////////////////////

    logic signed [35:0] acf_raw_re;
    logic signed [35:0] acf_raw_im;

    logic signed [15:0] I_d16;
    logic signed [15:0] Q_d16;

    logic signed [35:0] energy;

    logic stf_proposed;   // raw decision from stf_decision
    logic floor_stop;     // stf_fsm -> stf_decision: freeze the noise floor

/// Lag 16 Autocorrelator + Delay Line
    stf_acf I_stf_acf (
        .clk_i ( clk_i ),
        .rstn_i ( rstn_i ),
        // input IQ bus
        .I_i (I_i) ,
        .Q_i (Q_i),
        .IQ_valid_i (IQ_valid_i),
        // autocorrelation out
        .acf_re_o(acf_raw_re),
        .acf_im_o(acf_raw_im),
        .acf_valid_o(acf_valid_o),
        // To stf_energy
        .I_d16_o(I_d16),
        .Q_d16_o(Q_d16)
    );

/// Current Signal Energy
    stf_energy I_stf_energy (
        .clk_i ( clk_i ),
        .rstn_i ( rstn_i ),
        // input IQ bus
        .I_i (I_i) ,
        .Q_i (Q_i),
        .IQ_valid_i (IQ_valid_i),
        .I_d16_i (I_d16),
        .Q_d16_i (Q_d16),
        // Energy
        .E_o ( energy )
    );

/// STF Detection Proposal
    stf_decision I_stf_decision (
    	.clk_i    (clk_i),
    	.rstn_i   (rstn_i),
        .IQ_valid_i (IQ_valid_i),
        .floor_stop_i (floor_stop),
        // from stf_acf
    	.acf_re_i (acf_raw_re),
    	.acf_im_i (acf_raw_im),
        // from stf_energy
    	.energy_i (energy),
    	.stf_proposed_o(stf_proposed)
    );

/// STF qualification FSM: needs NUM_STF_HIGH consecutive proposals, then a one-cycle
/// stf_det_o pulse (starts cfo_coarse_est + LTF search). Waits in LTF_WAIT for the LTF stage:
/// ltf_miss -> re-arm now (false alarm); ltf_found -> NUM_STF_TIMEOUT hold-off, then re-arm.
    stf_fsm #(
        .NUM_STF_HIGH    ( 16  ),   // <= ~57: FOUND + 8 skip + 64 sum must end inside the STF
        .NUM_STF_TIMEOUT ( 128 ),   // after ltf_found (~pkt+320): re-arms ~pkt+450, same as the old 400 from FOUND
        .NUM_LTF_WAIT    ( 512 )    // watchdog; ltf_samp answers within ~300 samples of FOUND
    ) I_stf_fsm (
        .clk_i          ( clk_i        ),
        .rstn_i         ( rstn_i       ),
        .IQ_valid_i     ( IQ_valid_i   ),
        .stf_proposed_i ( stf_proposed ),
        .ltf_found_i    ( ltf_found_i  ),
        .ltf_miss_i     ( ltf_miss_i   ),
        .stf_det_o      ( stf_det_o    ),
        .floor_stop_o   ( floor_stop   )
    );

    assign acf_re_o = acf_raw_re;
    assign acf_im_o = acf_raw_im;

endmodule : stf_det

`default_nettype wire
