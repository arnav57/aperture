`timescale 1ns/1ps
`default_nettype none

module iris_core (
    input wire       clk_i,
    input wire       rstn_i,

    // ENET1 Data
    input wire       enet1_rx_tvalid,
    input wire [7:0] enet1_rx_tdata,
    input wire       enet1_rx_tlast,

    output wire      stf_det_o,

    // LTF stage
    output wire               ltf_found_o,
    output wire               ltf_miss_o,

    // To tx_ctrl (CSI sender)
    output wire               fft_done_o,       // counts every packet, even ones skipped by tx_busy_i
    output wire               csi_done_o,       // csi_buf is full, start sending
    output wire signed [15:0] cfo_angle_o,
    input  wire        [5:0]  csi_rd_addr_i,    // slot 0..51, data 1 cc later
    output wire        [63:0] csi_rd_data_o,    // { INT32 I, INT32 Q }
    input  wire               tx_busy_i         // sender is reading csi_buf: don't overwrite it
);
    // Byte Aligner Outputs
    logic signed [15:0] i;
    logic signed [15:0] q;
    logic               iq_valid;

    // stf_det outputs
    logic signed [35:0] acf_stf_re;
    logic signed [35:0] acf_stf_im;
    logic               acf_stf_valid;
    logic               stf_det;

    // ltf outputs (also fed back to stf_det's FSM)
    logic               ltf_found, ltf_miss;

    // cfo_coarse outputs
    logic signed [15:0] i_derot, q_derot;
    logic               iq_derot_valid;

    // ltf outputs to fft
    logic [5:0]  lts_rd_ptr;
    logic [31:0] lts_rd_data;
    logic        lts_rd_ready;

    // fft outputs to CSI
    logic        fft_done;
    logic [5:0]  fft_rd_addr;
    logic [35:0] fft_rd_data;

    // CSI outputs to TX ctrl
    logic        csi_done;

/// Byte Aligner
    iris_byte_align I_byte_align (
        .clk_i              ( clk_i             ),
        .rstn_i             ( rstn_i            ),
        .tvalid_i           ( enet1_rx_tvalid   ),
        .tdata_i            ( enet1_rx_tdata    ),
        .tlast_i            ( enet1_rx_tlast    ),
        .I_o                ( i                 ),
        .Q_o                ( q                 ),
        .valid_o            ( iq_valid          )
    );

/// STF Detect
    stf_det I_stf_det (
        .clk_i      ( clk_i    ),
        .rstn_i     ( rstn_i   ),
        .I_i        ( i        ),
        .Q_i        ( q        ),
        .IQ_valid_i ( iq_valid ),
       	.acf_re_o   (acf_stf_re),
        .acf_im_o   (acf_stf_im),
        .acf_valid_o(acf_stf_valid),
        .ltf_found_i(ltf_found),
        .ltf_miss_i (ltf_miss),
        .stf_det_o  (stf_det)
    );

/// Find + Correct Coarse CFO
    cfo_coarse cfo_coarse (
    	.clk_i      (clk_i),
    	.rstn_i     (rstn_i),
    	.I_i        (i),
    	.Q_i        (q),
    	.IQ_valid_i (iq_valid),
    	.stf_det_i  (stf_det),
    	.acf_re_i   (acf_stf_re),
    	.acf_im_i   (acf_stf_im),
    	.acf_valid_i(acf_stf_valid),
    	.I_o        (i_derot),
    	.Q_o        (q_derot),
    	.IQ_valid_o (iq_derot_valid),
    	.cfo_angle_o(cfo_angle_o)
    );

/// LTF Search (correlates the derotated stream)
    logic [15:0] lts0_end, lts1_end;
    ltf I_ltf (
        .clk_i       ( clk_i          ),
        .rstn_i      ( rstn_i         ),
        .I_i         ( i_derot        ),
        .Q_i         ( q_derot        ),
        .IQ_valid_i  ( iq_derot_valid ),
        .stf_det_i   ( stf_det        ),
        .ltf_found_o ( ltf_found      ),
        .ltf_miss_o  ( ltf_miss       ),
        .lts0_end_o  ( lts0_end       ),
        .lts1_end_o  ( lts1_end       ),
        // to fft
        .lts_rd_ptr_i   ( lts_rd_ptr   ),
        .lts_rd_data_o  ( lts_rd_data  ),
        .lts_rd_ready_o ( lts_rd_ready )
    );

/// FFT (like literally an FFT)
    fft I_fft (
    	.clk_i         (clk_i),
    	.rstn_i        (rstn_i),
    	.ltf_averaged_i(lts_rd_ready),
    	.lts_rd_ptr_o  (lts_rd_ptr),
    	.lts_rd_data_i (lts_rd_data),
        // to CSI + Send Block
    	.fft_done_o    (fft_done),
    	.bin_rd_addr_i (fft_rd_addr),
    	.bin_rd_data_o (fft_rd_data)
    );

/// CSI block (turn FFT output into actual CSI data)
    csi I_csi (
    	.clk_i        (clk_i),
    	.rstn_i       (rstn_i),
    	.fft_done_i   (fft_done & ~tx_busy_i),
    	.fft_rd_addr_o(fft_rd_addr),
    	.fft_rd_data_i(fft_rd_data),
    	.csi_done_o   (csi_done),
    	.csi_rd_addr_i(csi_rd_addr_i),
    	.csi_rd_data_o(csi_rd_data_o)
    );

/// Top level assignments
    assign stf_det_o     = stf_det;
    assign ltf_found_o   = ltf_found;
    assign ltf_miss_o    = ltf_miss;
    assign fft_done_o    = fft_done;
    assign csi_done_o    = csi_done;

endmodule : iris_core

`default_nettype wire
