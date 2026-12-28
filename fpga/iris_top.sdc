# ---------------------------------------------------------------------------
# Timing constraints for aperture: AI Enabled Wi-Fi Based Imaging
# Target: Terasic DE2-115 (EP4CE115F29C7)
# ---------------------------------------------------------------------------
# Modeled on the verilog-ethernet DE2-115 example design.
#
# Clock structure:
#   refclk_i [50 MHz] -> I_pll_0 (ALTPLL)
#     clk0 -> eth_clk_main  [125 MHz,  0 deg] (RGMII gtx_clk)
#     clk1 -> eth_clk_shift [125 MHz, 90 deg] (RGMII gtx_clk90)
#     clk2 -> dp_clk        [125 MHz,  0 deg] (compute domain)
# ENET1 RX clock (ENET1_RX_CLK) is an asynchronous input clock from the PHY.
# ---------------------------------------------------------------------------

# Board clock: 50 MHz oscillator on CLOCK_50 (PIN_Y2)
create_clock -period 20.000 -name {refclk_i} [get_ports {refclk_i}]

# Asynchronous board reset input
set_false_path -from [get_ports {rstn_i}] -to *

# Static status output (LED)
set_false_path -from * -to [get_ports {pll_lock_o}]

# Slide switch (synchronized in iris_top) and its LED
set_false_path -from [get_ports {sw_echo_i}] -to *
set_false_path -from * -to [get_ports {echo_mode_o}]

# Reset / control synchronizer false paths (std_rstn_sync / std_clk_ctrl)
set_false_path -to [get_registers -nowarn *I_rstn_sync_clk_ctrl|I_rst_sync|flop_r*]
set_false_path -to [get_registers -nowarn *I_data_sync_clk_en_s3r|flop_r*]

# ---------------------------------------------------------------------------
# verilog-ethernet / verilog-axis constraint procedures
# ---------------------------------------------------------------------------
source ../asic/external/verilog-ethernet/syn/quartus/eth_mac_1g_rgmii.sdc
source ../asic/external/verilog-ethernet/syn/quartus/rgmii_phy_if.sdc
source ../asic/external/verilog-ethernet/syn/quartus/rgmii_io.sdc
source ../asic/external/verilog-axis/syn/quartus/axis_async_fifo.sdc

# ---------------------------------------------------------------------------
# ENET1 RGMII MAC (eth_mac_1g_rgmii_fifo I_eth_mac_fifo)
# Constrains internal config syncs and the gtx_clk <-> compute_clk CDC FIFOs
# ---------------------------------------------------------------------------
constrain_eth_mac_1g_rgmii_inst "I_enet_1|I_eth_core|I_eth_mac|I_eth_mac_fifo|eth_mac_1g_rgmii_inst"
constrain_axis_async_fifo_inst "I_enet_1|I_eth_core|I_eth_mac|I_eth_mac_fifo|tx_fifo|fifo_inst"
constrain_axis_async_fifo_inst "I_enet_1|I_eth_core|I_eth_mac|I_eth_mac_fifo|rx_fifo|fifo_inst"

# ---------------------------------------------------------------------------
# ENET1 RGMII board interface
# RX: clocked by PHY-provided ENET1_RX_CLK (source-synchronous, DDR data)
# TX: see the end of this file
# ---------------------------------------------------------------------------
constrain_rgmii_input_pins "enet1" "ENET1_RX_CLK" "ENET1_RX_DV ENET1_RX_DATA*"

derive_pll_clocks
derive_clock_uncertainty

# ---------------------------------------------------------------------------
# ENET1 RGMII TX: data launched by clk[0] (0 deg), ENET1_GTX_CLK driven by clk[1] (90 deg)
#
# Replaces constrain_rgmii_output_pins, which takes one clock for both jobs. We gave it clk[0],
# but GTX_CLK really comes from clk[1], so Quartus assumed zero clock delay and reported a false
# -0.235 ns. Must stay after derive_pll_clocks: the false paths need the PLL clocks to exist.
# ---------------------------------------------------------------------------
set tx_data_clk {I_clkgen|I_pll_0|altpll_component|auto_generated|pll1|clk[0]}
set tx_fwd_clk  {I_clkgen|I_pll_0|altpll_component|auto_generated|pll1|clk[1]}
set tx_pins     {ENET1_TX_EN ENET1_TX_DATA*}

create_generated_clock -name enet1_tx_clk_125m -source [get_pins $tx_fwd_clk] [get_ports {ENET1_GTX_CLK}]

# PHY needs 1 ns setup and 1 ns hold, on both clock edges (DDR)
set_output_delay -add_delay -clock enet1_tx_clk_125m -max  1 [get_ports $tx_pins]
set_output_delay -add_delay -clock enet1_tx_clk_125m -min -1 [get_ports $tx_pins]
set_output_delay -add_delay -clock enet1_tx_clk_125m -max  1 -clock_fall [get_ports $tx_pins]
set_output_delay -add_delay -clock enet1_tx_clk_125m -min -1 -clock_fall [get_ports $tx_pins]

# DDR: setup is checked same edge to same edge (2 ns later), hold against the opposite edge
set_false_path -setup -rise_from [get_clocks $tx_data_clk] -fall_to [get_clocks enet1_tx_clk_125m]
set_false_path -setup -fall_from [get_clocks $tx_data_clk] -rise_to [get_clocks enet1_tx_clk_125m]
set_false_path -hold  -rise_from [get_clocks $tx_data_clk] -rise_to [get_clocks enet1_tx_clk_125m]
set_false_path -hold  -fall_from [get_clocks $tx_data_clk] -fall_to [get_clocks enet1_tx_clk_125m]

# rgmii_tx_clk_1/2 set the GTX_CLK pattern. They are constant (1/0) at 1 Gbps and only toggle at
# 10/100 Mbps, which this design does not support (the IQ stream needs gigabit).
set tx_phy_if "I_enet_1|I_eth_core|I_eth_mac|I_eth_mac_fifo|eth_mac_1g_rgmii_inst|rgmii_phy_if_inst"
set_false_path -from [get_registers "$tx_phy_if|rgmii_tx_clk_1 $tx_phy_if|rgmii_tx_clk_2"] -to [get_clocks $tx_fwd_clk]
