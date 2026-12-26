`timescale 1ns/1ps
`default_nettype none

module csi (
    input wire clk_i,
    input wire rstn_i,

    // Done pulse + bin read port of the FFT (data 1 cc after address)
    input  wire        fft_done_i,
    output wire [5:0]  fft_rd_addr_o,
    input  wire [35:0] fft_rd_data_i,   // format: { INT18 (I), INT18 (Q) }

    // Done pulse + read port for the sender (data 1 cc after address, slots 0..51)
    output wire        csi_done_o,
    input  wire [5:0]  csi_rd_addr_i,
    output wire [63:0] csi_rd_data_o    // format: { INT32 (I), INT32 (Q) }
);

    logic [5:0]  csi_wr_addr;
    logic [63:0] csi_wr_data;
    logic        csi_wr_en;

/// Copy + Reorder + Sign Correction
    csi_ctrl I_csi_ctrl (
        .clk_i         ( clk_i         ),
        .rstn_i        ( rstn_i        ),
        .fft_done_i    ( fft_done_i    ),
        .csi_done_o    ( csi_done_o    ),
        .fft_rd_data_i ( fft_rd_data_i ),
        .fft_rd_addr_o ( fft_rd_addr_o ),
        .csi_wr_addr_o ( csi_wr_addr   ),
        .csi_wr_data_o ( csi_wr_data   ),
        .csi_wr_en_o   ( csi_wr_en     )
    );

/// CSI Storage
    csi_buf I_csi_buf (
        .clk_i     ( clk_i         ),
        .rd_addr_i ( csi_rd_addr_i ),
        .rd_data_o ( csi_rd_data_o ),
        .wr_addr_i ( csi_wr_addr   ),
        .wr_data_i ( csi_wr_data   ),
        .wr_en_i   ( csi_wr_en     )
    );

endmodule : csi

`default_nettype wire
