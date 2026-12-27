`resetall
`timescale 1ns/1ps
`default_nettype none

module ethernet #(
	// This port's own address. Every instance needs a different MAC and IP
	parameter logic [47:0] LOCAL_MAC    = 48'h02_00_00_00_00_00,
	parameter logic [31:0] LOCAL_IP     = {8'd192, 8'd168, 8'd1, 8'd128},

	// Only UDP packets sent to LOCAL_IP:RX_PORT are passed on, everything else is dropped
	parameter logic [15:0] RX_PORT      = 16'd6000,

	// Where transmitted packets go
	//   1 = back to whoever sent the last accepted packet         (same cable back)
	//   0 = always to TX_DEST_IP:TX_DEST_PORT, from TX_SRC_PORT   (different cable back)
	parameter bit          TX_REPLY     = 1'b1,
	parameter logic [31:0] TX_DEST_IP   = {8'd192, 8'd168, 8'd1, 8'd100},
	parameter logic [15:0] TX_DEST_PORT = 16'd5001,
	parameter logic [15:0] TX_SRC_PORT  = 16'd5001
) (
	input  wire        clk_125_i         ,
	input  wire        clk_125_90_i      ,
	input  wire        rstn_clk_125_i    ,

	// Our Logic clock
	input  wire        compute_clk_i     ,
	input  wire        rstn_compute_clk_i,

	// UDP RX stream (data from MAC to us)
	output wire [7:0]  udp_rx_tdata      ,
	output wire        udp_rx_tvalid     ,
	input  wire        udp_rx_tready     ,
	output wire        udp_rx_tlast      ,
	output wire        udp_rx_tuser      ,

	// UDP TX header handshake: once per packet, before its payload
	input  wire        udp_tx_hdr_valid  ,
	output wire        udp_tx_hdr_ready  ,

	// UDP TX stream (data from us to MAC)
	input  wire [7:0]  udp_tx_tdata      ,
	input  wire        udp_tx_tvalid     ,
	output wire        udp_tx_tready     ,
	input  wire        udp_tx_tlast      ,
	input  wire        udp_tx_tuser      ,

	// RGMII Pins
	output wire        ENET1_GTX_CLK     ,
	output wire        ENET1_TX_EN       ,
	output wire [ 3:0] ENET1_TX_DATA     ,
	input  wire        ENET1_RX_CLK      ,
	input  wire        ENET1_RX_DV       ,
	input  wire [ 3:0] ENET1_RX_DATA
);

axis_if udp_rx_stream (.clk(compute_clk_i), .rstn(rstn_compute_clk_i));
axis_if udp_tx_stream (.clk(compute_clk_i), .rstn(rstn_compute_clk_i));

// Core drives the RX stream, we drive tready
assign udp_rx_tdata        = udp_rx_stream.tdata;
assign udp_rx_tvalid       = udp_rx_stream.tvalid;
assign udp_rx_tlast        = udp_rx_stream.tlast;
assign udp_rx_tuser        = udp_rx_stream.tuser;
assign udp_rx_stream.tready = udp_rx_tready;

// We drive the TX stream, core drives tready
assign udp_tx_stream.tdata  = udp_tx_tdata;
assign udp_tx_stream.tvalid = udp_tx_tvalid;
assign udp_tx_stream.tlast  = udp_tx_tlast;
assign udp_tx_stream.tuser  = udp_tx_tuser;
assign udp_tx_tready        = udp_tx_stream.tready;

ethernet_core #(
	.LOCAL_MAC   (LOCAL_MAC   ),
	.LOCAL_IP    (LOCAL_IP    ),
	.RX_PORT     (RX_PORT     ),
	.TX_REPLY    (TX_REPLY    ),
	.TX_DEST_IP  (TX_DEST_IP  ),
	.TX_DEST_PORT(TX_DEST_PORT),
	.TX_SRC_PORT (TX_SRC_PORT )
) I_eth_core (
	.clk_125_i         (clk_125_i         ),
	.clk_125_90_i      (clk_125_90_i      ),
	.rstn_clk_125_i    (rstn_clk_125_i    ),
	.compute_clk_i     (compute_clk_i     ),
	.rstn_compute_clk_i(rstn_compute_clk_i),
	.udp_rx_stream     (udp_rx_stream     ),
	.udp_tx_hdr_valid  (udp_tx_hdr_valid  ),
	.udp_tx_hdr_ready  (udp_tx_hdr_ready  ),
	.udp_tx_stream     (udp_tx_stream     ),
	.enet1_gtx_clk     (ENET1_GTX_CLK     ),
	.enet1_tx_en       (ENET1_TX_EN       ),
	.enet1_tx_data     (ENET1_TX_DATA     ),
	.enet1_rx_clk      (ENET1_RX_CLK      ),
	.enet1_rx_dv       (ENET1_RX_DV       ),
	.enet1_rx_data     (ENET1_RX_DATA     )
);

endmodule : ethernet

`default_nettype wire