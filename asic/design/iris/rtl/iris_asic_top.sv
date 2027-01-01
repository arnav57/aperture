`timescale 1ns/1ps
`default_nettype none

/// ASIC top: iris_core + tx_ctrl, bytes in and bytes out (28 signal pads).
/// Taking iris_core alone to pads would need about 100 of them, mostly for the 64-bit CSI read bus.
/// Clock, reset and supplies come from outside: no PLL, no Ethernet MAC, no echo mode.
module iris_asic_top (
    input wire        clk_i,
    input wire        rstn_i,        // may be released at any time, synchronized below

    // IQ bytes in. No tready: the core always takes a byte
    input wire  [7:0] rx_tdata_i,
    input wire        rx_tvalid_i,
    input wire        rx_tlast_i,

    // CSI packets out: header handshake once per packet, then 432 bytes
    output wire       hdr_valid_o,
    input  wire       hdr_ready_i,
    output wire [7:0] tdata_o,
    output wire       tvalid_o,
    output wire       tlast_o,
    input  wire       tready_i,

    // Status
    output wire       stf_det_o,
    output wire       ltf_found_o,
    output wire       ltf_miss_o
);

    logic rstn_sync;
    std_rstn_sync I_rstn_sync (
        .clk_i              ( clk_i         ),
        .rstn_i             ( rstn_i        ),
        .rstn_o             ( rstn_sync     )
    );

    logic               fft_done, csi_done, tx_busy;
    logic signed [15:0] cfo_angle;
    logic        [5:0]  csi_rd_addr;
    logic        [63:0] csi_rd_data;

    iris_core I_core (
        .clk_i              ( clk_i         ),
        .rstn_i             ( rstn_sync     ),
        .enet1_rx_tdata     ( rx_tdata_i    ),
        .enet1_rx_tvalid    ( rx_tvalid_i   ),
        .enet1_rx_tlast     ( rx_tlast_i    ),
        .stf_det_o          ( stf_det_o     ),
        .ltf_found_o        ( ltf_found_o   ),
        .ltf_miss_o         ( ltf_miss_o    ),
        .fft_done_o         ( fft_done      ),
        .csi_done_o         ( csi_done      ),
        .cfo_angle_o        ( cfo_angle     ),
        .csi_rd_addr_i      ( csi_rd_addr   ),
        .csi_rd_data_o      ( csi_rd_data   ),
        .tx_busy_i          ( tx_busy       )
    );

    tx_ctrl I_tx_ctrl (
        .clk_i              ( clk_i         ),
        .rstn_i             ( rstn_sync     ),
        .fft_done_i         ( fft_done      ),
        .csi_done_i         ( csi_done      ),
        .cfo_angle_i        ( cfo_angle     ),
        .csi_rd_addr_o      ( csi_rd_addr   ),
        .csi_rd_data_i      ( csi_rd_data   ),
        .busy_o             ( tx_busy       ),
        .hdr_valid_o        ( hdr_valid_o   ),
        .hdr_ready_i        ( hdr_ready_i   ),
        .tready_i           ( tready_i      ),
        .tdata_o            ( tdata_o       ),
        .tvalid_o           ( tvalid_o      ),
        .tlast_o            ( tlast_o       )
    );

endmodule : iris_asic_top

`default_nettype wire
