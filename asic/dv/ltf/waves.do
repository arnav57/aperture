# Wave layout for ltf_ccf_test.  From asic/sim/<run folder>:
#     vsim -view vsim.wlf -do ../../dv/ltf/waves.do
# (close any running Questa session first: single-seat licence)
onerror {resume}
quietly set T vsim:/ltf_ccf

add wave -noupdate -divider {Inputs (derotated stream)}
add wave -noupdate $T/clk_i
add wave -noupdate $T/rstn_i
add wave -noupdate $T/IQ_valid_i
add wave -noupdate -radix decimal -format Analog-Step -height 70 -min -20000 -max 20000 $T/I_i
add wave -noupdate -radix decimal -format Analog-Step -height 70 -min -20000 -max 20000 $T/Q_i

add wave -noupdate -divider {Correlation c[n] (valid t+7)}
add wave -noupdate $T/terms_valid_r
add wave -noupdate $T/ccf_valid_o
add wave -noupdate -radix decimal -format Analog-Step -height 90 -min -700000 -max 700000 $T/ccf_re_o
add wave -noupdate -radix decimal -format Analog-Step -height 90 -min -700000 -max 700000 $T/ccf_im_o

add wave -noupdate -divider {Window energy E64}
add wave -noupdate -radix unsigned -format Analog-Step -height 70 -min 0 -max 3000000000 $T/energy_r

add wave -noupdate -divider {Metric (valid t+11): |c|^2 vs 63*E64}
add wave -noupdate $T/metric_valid_o
add wave -noupdate -radix unsigned -format Analog-Step -height 110 -min 0 -max 250000000000 $T/mag_sq_o
add wave -noupdate -radix unsigned -format Analog-Step -height 110 -min 0 -max 250000000000 $T/thresh
add wave -noupdate -radix unsigned $T/energy_o
add wave -noupdate -color yellow $T/above_o

add wave -noupdate -divider {Coefficient k=63 sees the newest sample, k=0 the oldest}
add wave -noupdate -radix decimal {vsim:/ltf_ccf/gen_per_tap_terms[63]/y_re}
add wave -noupdate -radix decimal {vsim:/ltf_ccf/gen_per_tap_terms[0]/y_re}

configure wave -namecolwidth 230 -valuecolwidth 110 -timelineunits us
update
wave zoom full
