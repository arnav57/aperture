`timescale 1ns/1ps
`default_nettype none


module tx_echo_ctrl(
    input wire clk_i,
    input wire rstn_i,
    input wire en_i,

    // from ethernet RX
    input  wire [7:0] rx_tdata_i,
    input  wire       rx_tvalid_i,
    input  wire       rx_tlast_i,
    output wire       rx_tready_o,
    // to ethernet TX
    output wire       hdr_valid_o,
    input  wire       hdr_ready_i,
    output wire [7:0] tdata_o,
    output wire       tvalid_o,
    output wire       tlast_o,
    input  wire       tready_i,
    output wire       busy_o         // a packet is open
);

    logic in_packet_r;
    assign hdr_valid_o = en_i & rx_tvalid_i & ~in_packet_r;

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            in_packet_r <= 1'd0;
        end else if (hdr_valid_o & hdr_ready_i) begin
            in_packet_r <= 1'd1;
        end else if (tvalid_o & tready_i & rx_tlast_i) begin
            in_packet_r <= 1'd0;
        end
    end

    assign tdata_o     = rx_tdata_i;
    assign tlast_o     = rx_tlast_i;
    assign tvalid_o    = rx_tvalid_i & in_packet_r;
    assign rx_tready_o = en_i ? (tready_i & in_packet_r) : 1'd1;
    assign busy_o      = in_packet_r;

endmodule : tx_echo_ctrl

`default_nettype wire
