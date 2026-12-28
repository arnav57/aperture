`timescale 1ns/1ps
`default_nettype none

module iris_top (

    // Main Refclk and ASIC Reset
    input wire         refclk_i,
    input wire         rstn_i,

    // SW[0]: 0 = send CSI, 1 = echo every UDP packet back (cable / link test)
    input wire         sw_echo_i,
    // SW[1]: 0 = send data to ENET1, 1 = send data to ENET0
    input wire         sw_dc_i,

    // Status Out
    output wire        pll_lock_o,
    output wire        stf_det_o,
    output wire        ltf_found_o,
    output wire        ltf_miss_o,
    output wire        echo_mode_o,
    output wire        dc_mode_o,

    // RGMII Pins (ENET0/1)
	output wire        ENET0_GTX_CLK     ,
	output wire        ENET0_TX_EN       ,
	output wire [3:0]  ENET0_TX_DATA     ,
	input  wire        ENET0_RX_CLK      ,
	input  wire        ENET0_RX_DV       ,
	input  wire [3:0]  ENET0_RX_DATA     ,
	output wire        ENET0_RST_N       ,

	output wire        ENET1_GTX_CLK     ,
	output wire        ENET1_TX_EN       ,
	output wire [3:0]  ENET1_TX_DATA     ,
	input  wire        ENET1_RX_CLK      ,
	input  wire        ENET1_RX_DV       ,
	input  wire [3:0]  ENET1_RX_DATA     ,
	output wire        ENET1_RST_N

);


/// Clock + Reset Generation

    logic eth_clk_main, eth_clk_shift, dp_clk;
    logic eth_clk_main_fr, eth_clk_shift_fr, dp_clk_fr;
    logic rstn_eth_clk, rstn_dp_clk;

    iris_clkgen I_clkgen (
        .refclk_i               ( refclk_i              ),
        .rstn_i                 ( rstn_i                ),
        // gated clocks
        .eth_clk_main_o         ( eth_clk_main          ),
        .eth_clk_shift_o        ( eth_clk_shift         ),
        .dp_clk_o               ( dp_clk                ),
        // free running clocks
        .eth_clk_main_fr_o      ( eth_clk_main_fr          ),
        .eth_clk_shift_fr_o     ( eth_clk_shift_fr         ),
        .dp_clk_fr_o            ( dp_clk_fr                ),
        // sync resets + status
        .rstn_eth_clk_o         ( rstn_eth_clk          ),
        .rstn_dp_clk_o          ( rstn_dp_clk           ),
        .pll_lock_o             ( pll_lock_o            )
    );

/// Ethernet 1 Stack

    logic [7:0] enet1_rx_tdata;
    logic       enet1_rx_tvalid, enet1_rx_tready, enet1_rx_tlast;

    // CSI sender (tx_ctrl)
    logic       csi_hdr_valid, csi_hdr_ready;
    logic [7:0] csi_tdata;
    logic       csi_tvalid, csi_tready, csi_tlast;
    logic       tx_busy;

    // echo (tx_echo_ctrl)
    logic       echo_hdr_valid, echo_hdr_ready;
    logic [7:0] echo_tdata;
    logic       echo_tvalid, echo_tready, echo_tlast;
    logic       echo_busy;

    // whichever of the two is selected -> ethernet
    logic       tx_hdr_valid, tx_hdr_ready;
    logic [7:0] tx_tdata;
    logic       tx_tvalid, tx_tready, tx_tlast;

/// Mode switch. Only changes between packets
    logic sw_echo, echo_mode_r, rx_in_pkt_r, can_switch;
    logic sw_dc, dc_mode_r;

    std_data_sync I_sync_sw_echo (
        .clk_i  ( dp_clk_fr   ),
        .rstn_i ( rstn_dp_clk ),
        .data_i ( sw_echo_i   ),
        .data_o ( sw_echo     )
    );

    std_data_sync I_sync_sw_dc (
        .clk_i  ( dp_clk_fr   ),
        .rstn_i ( rstn_dp_clk ),
        .data_i ( sw_dc_i     ),
        .data_o ( sw_dc       )
    );

    assign can_switch = ~enet1_rx_tvalid & (echo_mode_r ? ~echo_busy : (~tx_busy & ~rx_in_pkt_r));

    always_ff @(posedge dp_clk_fr, negedge rstn_dp_clk) begin
        if (~rstn_dp_clk) begin
            echo_mode_r <= 1'b0;
            dc_mode_r   <= 1'b0;
            rx_in_pkt_r <= 1'b0;
        end else begin
            if (can_switch)                        echo_mode_r <= sw_echo;
            if (can_switch)                        dc_mode_r   <= sw_dc;
            if (enet1_rx_tvalid & enet1_rx_tready) rx_in_pkt_r <= ~enet1_rx_tlast;
        end
    end
    assign echo_mode_o = echo_mode_r;
    assign dc_mode_o   = dc_mode_r;

/// Transmit mux
    assign tx_hdr_valid   = echo_mode_r ? echo_hdr_valid : csi_hdr_valid;
    assign tx_tvalid      = echo_mode_r ? echo_tvalid    : csi_tvalid;
    assign tx_tdata       = echo_mode_r ? echo_tdata     : csi_tdata;
    assign tx_tlast       = echo_mode_r ? echo_tlast     : csi_tlast;
    assign csi_hdr_ready  = tx_hdr_ready & ~echo_mode_r;
    assign csi_tready     = tx_tready    & ~echo_mode_r;
    assign echo_hdr_ready = tx_hdr_ready &  echo_mode_r;
    assign echo_tready    = tx_tready    &  echo_mode_r;

/// Transmit demux: the selected port gets the valids and gives the readys, the other one sees nothing.
/// tdata/tlast go to both, a port ignores them while its tvalid is low.
    logic enet0_tx_hdr_valid, enet0_tx_hdr_ready, enet0_tx_tvalid, enet0_tx_tready;
    logic enet1_tx_hdr_valid, enet1_tx_hdr_ready, enet1_tx_tvalid, enet1_tx_tready;

    assign enet0_tx_hdr_valid = tx_hdr_valid &  dc_mode_r;
    assign enet0_tx_tvalid    = tx_tvalid    &  dc_mode_r;
    assign enet1_tx_hdr_valid = tx_hdr_valid & ~dc_mode_r;
    assign enet1_tx_tvalid    = tx_tvalid    & ~dc_mode_r;
    assign tx_hdr_ready       = dc_mode_r ? enet0_tx_hdr_ready : enet1_tx_hdr_ready;
    assign tx_tready          = dc_mode_r ? enet0_tx_tready    : enet1_tx_tready;

    assign ENET0_RST_N = rstn_i;
    assign ENET1_RST_N = rstn_i;

    ethernet I_enet_1 (
        // Clocks and Resets
        .clk_125_i          ( eth_clk_main_fr       ),
        .clk_125_90_i       ( eth_clk_shift_fr      ),
        .rstn_clk_125_i     ( rstn_eth_clk          ),
        .compute_clk_i      ( dp_clk_fr             ),
        .rstn_compute_clk_i ( rstn_dp_clk           ),
        // AXI-S i/f from Ethernet 1 MAC
        .udp_rx_tdata       ( enet1_rx_tdata        ),
        .udp_rx_tvalid      ( enet1_rx_tvalid       ),
        .udp_rx_tready      ( enet1_rx_tready       ),
        .udp_rx_tlast       ( enet1_rx_tlast        ),
        .udp_rx_tuser       ( /* FLOATING */        ),
        // AXI-S i/f to Ethernet 1 MAC
        .udp_tx_hdr_valid   ( enet1_tx_hdr_valid    ),
        .udp_tx_hdr_ready   ( enet1_tx_hdr_ready    ),
        .udp_tx_tdata       ( tx_tdata              ),
        .udp_tx_tvalid      ( enet1_tx_tvalid       ),
        .udp_tx_tready      ( enet1_tx_tready       ),
        .udp_tx_tlast       ( tx_tlast              ),
        .udp_tx_tuser       ( 1'b0                  ),
        // Top Level ENET1 Pins
        .ENET1_GTX_CLK      ( ENET1_GTX_CLK         ),
        .ENET1_TX_EN        ( ENET1_TX_EN           ),
        .ENET1_TX_DATA      ( ENET1_TX_DATA         ),
        .ENET1_RX_CLK       ( ENET1_RX_CLK          ),
        .ENET1_RX_DV        ( ENET1_RX_DV           ),
        .ENET1_RX_DATA      ( ENET1_RX_DATA         )
    );

/// Ethernet 0 Stack (different cable modes): only sends, always to the PC on the second cable.
/// Its own MAC, and its own subnet so the PC can tell the two ports apart.
    ethernet #(
        .LOCAL_MAC          ( 48'h02_00_00_00_00_01             ),
        .LOCAL_IP           ( {8'd192, 8'd168, 8'd2, 8'd128}    ),
        .TX_REPLY           ( 1'b0                              ),
        .TX_DEST_IP         ( {8'd192, 8'd168, 8'd2, 8'd10}     )
    ) I_enet_0 (
        // Clocks and Resets
        .clk_125_i          ( eth_clk_main_fr       ),
        .clk_125_90_i       ( eth_clk_shift_fr      ),
        .rstn_clk_125_i     ( rstn_eth_clk          ),
        .compute_clk_i      ( dp_clk_fr             ),
        .rstn_compute_clk_i ( rstn_dp_clk           ),
        // AXI-S i/f from Ethernet 0 MAC (not used, always ready so nothing piles up)
        .udp_rx_tdata       ( /* FLOATING */        ),
        .udp_rx_tvalid      ( /* FLOATING */        ),
        .udp_rx_tready      ( 1'b1                  ),
        .udp_rx_tlast       ( /* FLOATING */        ),
        .udp_rx_tuser       ( /* FLOATING */        ),
        // AXI-S i/f to Ethernet 0 MAC (tdata/tlast are shared with ENET1)
        .udp_tx_hdr_valid   ( enet0_tx_hdr_valid    ),
        .udp_tx_hdr_ready   ( enet0_tx_hdr_ready    ),
        .udp_tx_tdata       ( tx_tdata              ),
        .udp_tx_tvalid      ( enet0_tx_tvalid       ),
        .udp_tx_tready      ( enet0_tx_tready       ),
        .udp_tx_tlast       ( tx_tlast              ),
        .udp_tx_tuser       ( 1'b0                  ),
        // Top Level ENET0 Pins (the module calls its pins ENET1_* whichever port it is on)
        .ENET1_GTX_CLK      ( ENET0_GTX_CLK         ),
        .ENET1_TX_EN        ( ENET0_TX_EN           ),
        .ENET1_TX_DATA      ( ENET0_TX_DATA         ),
        .ENET1_RX_CLK       ( ENET0_RX_CLK          ),
        .ENET1_RX_DV        ( ENET0_RX_DV           ),
        .ENET1_RX_DATA      ( ENET0_RX_DATA         )
    );


/// Iris Core
    logic               fft_done, csi_done;
    logic signed [15:0] cfo_angle;
    logic        [5:0]  csi_rd_addr;
    logic        [63:0] csi_rd_data;

    // the core has no tready and would count a stalled byte twice, so it gets no data at all in echo mode
    iris_core I_core (
        .clk_i              ( dp_clk_fr                 ),
        .rstn_i             ( rstn_dp_clk               ),
        .enet1_rx_tdata     ( enet1_rx_tdata            ),
        .enet1_rx_tvalid    ( enet1_rx_tvalid & ~echo_mode_r ),
        .enet1_rx_tlast     ( enet1_rx_tlast            ),
        .stf_det_o          ( stf_det_o                 ),
        .ltf_found_o        ( ltf_found_o               ),
        .ltf_miss_o         ( ltf_miss_o                ),
        .fft_done_o         ( fft_done                  ),
        .csi_done_o         ( csi_done                  ),
        .cfo_angle_o        ( cfo_angle                 ),
        .csi_rd_addr_i      ( csi_rd_addr               ),
        .csi_rd_data_o      ( csi_rd_data               ),
        .tx_busy_i          ( tx_busy                   )
    );

/// CSI Sender
    tx_ctrl I_tx_ctrl (
        .clk_i              ( dp_clk_fr                 ),
        .rstn_i             ( rstn_dp_clk               ),
        // from iris_core
        .fft_done_i         ( fft_done                  ),
        .csi_done_i         ( csi_done                  ),
        .cfo_angle_i        ( cfo_angle                 ),
        .csi_rd_addr_o      ( csi_rd_addr               ),
        .csi_rd_data_i      ( csi_rd_data               ),
        .busy_o             ( tx_busy                   ),
        // to ethernet
        .hdr_valid_o        ( csi_hdr_valid             ),
        .hdr_ready_i        ( csi_hdr_ready             ),
        .tready_i           ( csi_tready                ),
        .tdata_o            ( csi_tdata                 ),
        .tvalid_o           ( csi_tvalid                ),
        .tlast_o            ( csi_tlast                 )
    );

/// Echo
    tx_echo_ctrl I_tx_echo_ctrl (
        .clk_i              ( dp_clk_fr                 ),
        .rstn_i             ( rstn_dp_clk               ),
        .en_i               ( echo_mode_r               ),
        // from ethernet RX
        .rx_tdata_i         ( enet1_rx_tdata            ),
        .rx_tvalid_i        ( enet1_rx_tvalid           ),
        .rx_tlast_i         ( enet1_rx_tlast            ),
        .rx_tready_o        ( enet1_rx_tready           ),
        // to ethernet TX
        .hdr_valid_o        ( echo_hdr_valid            ),
        .hdr_ready_i        ( echo_hdr_ready            ),
        .tdata_o            ( echo_tdata                ),
        .tvalid_o           ( echo_tvalid               ),
        .tlast_o            ( echo_tlast                ),
        .tready_i           ( echo_tready               ),
        .busy_o             ( echo_busy                 )
    );

endmodule : iris_top

`default_nettype wire
