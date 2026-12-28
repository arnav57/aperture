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
# ENET0/ENET1 RX clocks (ENETx_RX_CLK) are asynchronous input clocks from the PHYs.
# ---------------------------------------------------------------------------

# Board clock: 50 MHz oscillator on CLOCK_50 (PIN_Y2)
create_clock -period 20.000 -name {refclk_i} [get_ports {refclk_i}]

# Asynchronous board reset input
set_false_path -from [get_ports {rstn_i}] -to *

# Static status output (LED)
set_false_path -from * -to [get_ports {pll_lock_o}]

# Slide switches (synchronized in iris_top) and their LEDs
set_false_path -from [get_ports {sw_echo_i sw_dc_i}] -to *
set_false_path -from * -to [get_ports {echo_mode_o dc_mode_o}]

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
# Per port: MAC internals (config syncs, gtx_clk <-> compute_clk CDC FIFOs) and RGMII RX pins
# RX is clocked by the PHY-provided ENETx_RX_CLK (source-synchronous, DDR data)
# ---------------------------------------------------------------------------
foreach n {0 1} {
    set mac "I_enet_${n}|I_eth_core|I_eth_mac|I_eth_mac_fifo"
    constrain_eth_mac_1g_rgmii_inst "${mac}|eth_mac_1g_rgmii_inst"
    constrain_axis_async_fifo_inst  "${mac}|tx_fifo|fifo_inst"
    constrain_axis_async_fifo_inst  "${mac}|rx_fifo|fifo_inst"
    constrain_rgmii_input_pins "enet${n}" "ENET${n}_RX_CLK" "ENET${n}_RX_DV ENET${n}_RX_DATA*"
}

derive_pll_clocks
derive_clock_uncertainty

# ---------------------------------------------------------------------------
# RGMII TX pins, per port: data launched by clk[0] (0 deg), ENETx_GTX_CLK driven by clk[1] (90 deg)
#
# Replaces constrain_rgmii_output_pins, which takes one clock for both jobs. We gave it clk[0],
# but GTX_CLK really comes from clk[1], so Quartus assumed zero clock delay and reported a false
# -0.235 ns. Must stay after derive_pll_clocks: the false paths need the PLL clocks to exist.
# ---------------------------------------------------------------------------
set tx_data_clk {I_clkgen|I_pll_0|altpll_component|auto_generated|pll1|clk[0]}
set tx_fwd_clk  {I_clkgen|I_pll_0|altpll_component|auto_generated|pll1|clk[1]}

foreach n {0 1} {
    set tx_pins "ENET${n}_TX_EN ENET${n}_TX_DATA*"
    set tx_clk  "enet${n}_tx_clk_125m"

    create_generated_clock -name $tx_clk -source [get_pins $tx_fwd_clk] [get_ports "ENET${n}_GTX_CLK"]

    # PHY needs 1 ns setup and 1 ns hold, on both clock edges (DDR)
    set_output_delay -add_delay -clock $tx_clk -max  1 [get_ports $tx_pins]
    set_output_delay -add_delay -clock $tx_clk -min -1 [get_ports $tx_pins]
    set_output_delay -add_delay -clock $tx_clk -max  1 -clock_fall [get_ports $tx_pins]
    set_output_delay -add_delay -clock $tx_clk -min -1 -clock_fall [get_ports $tx_pins]

    # DDR: setup is checked same edge to same edge (2 ns later), hold against the opposite edge
    set_false_path -setup -rise_from [get_clocks $tx_data_clk] -fall_to [get_clocks $tx_clk]
    set_false_path -setup -fall_from [get_clocks $tx_data_clk] -rise_to [get_clocks $tx_clk]
    set_false_path -hold  -rise_from [get_clocks $tx_data_clk] -rise_to [get_clocks $tx_clk]
    set_false_path -hold  -fall_from [get_clocks $tx_data_clk] -fall_to [get_clocks $tx_clk]

    # rgmii_tx_clk_1/2 set the GTX_CLK pattern. They are constant (1/0) at 1 Gbps and only toggle at
    # 10/100 Mbps, which this design does not support (the IQ stream needs gigabit).
    set tx_phy_if "I_enet_${n}|I_eth_core|I_eth_mac|I_eth_mac_fifo|eth_mac_1g_rgmii_inst|rgmii_phy_if_inst"
    set_false_path -from [get_registers "$tx_phy_if|rgmii_tx_clk_1 $tx_phy_if|rgmii_tx_clk_2"] -to [get_clocks $tx_fwd_clk]
}
