`timescale 1ns/1ps
`default_nettype none

module stf_decision (
    input wire clk_i,
    input wire rstn_i,
    input wire IQ_valid_i,
    input wire floor_stop_i,   // from stf_fsm: freeze the noise floor outside IDLE

    // From stf_acf
    input wire signed [35:0] acf_re_i,
    input wire signed [35:0] acf_im_i,

    // From stf_energy
    input wire signed [35:0] energy_i,

    // Propose an STF Detection
    output wire stf_proposed_o // raw single-threshold decision, qualified by stf_fsm
);
    localparam int SHIFT          = 0;
    localparam int SHIFTED_WIDTH  = 36 - SHIFT;
    localparam int DECISION_WIDTH = 2 * SHIFTED_WIDTH + 1;

    // Pipeline (needed to close 150 MHz with full-width 36x36 squares):
    //   input regs (1, shared by every path below so not counted in DEC_LAT)
    //   square (1) + SQ_PIPE extra stages + add / threshold (1) + registered compare (1)
    localparam int SQ_PIPE = 2;
    localparam int DEC_LAT = SQ_PIPE + 3;     // = 5 cc from acf_*_r/energy_in_r to acf_above_threshold_r

//// Input registers: energy_r (stf_energy) is an accumulator, so it cannot be packed into the
//// multiplier's own input registers. Everything below uses these copies, so ACF, energy and
//// noise floor all move by the same 1 cc.
    logic signed [35:0] acf_re_r, acf_im_r, energy_in_r;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            acf_re_r    <= 36'd0;
            acf_im_r    <= 36'd0;
            energy_in_r <= 36'd0;
        end else begin
            acf_re_r    <= acf_re_i;
            acf_im_r    <= acf_im_i;
            energy_in_r <= energy_i;
        end
    end

//// scale down acf/energy inputs by ASR by SHIFT bits
    logic signed [SHIFTED_WIDTH-1:0] acf_raw_re_shift;
    logic signed [SHIFTED_WIDTH-1:0] acf_raw_im_shift;
    logic signed [SHIFTED_WIDTH-1:0] energy_shift;

    assign acf_raw_re_shift = (acf_re_r >>> SHIFT);
    assign acf_raw_im_shift = (acf_im_r >>> SHIFT);
    assign energy_shift     = (energy_in_r >>> SHIFT);

//// calculate |acf|^2 = Re{acf}^2 + Im{acf}^2
    // 2 + SQ_PIPE cc pipeline latency
    logic signed [DECISION_WIDTH-1:0] acf_abs_sq;
    cmp_abs_sq #(
        .INPUT_WIDTH ( SHIFTED_WIDTH ),
        .EXTRA_PIPE  ( SQ_PIPE       )
    ) I_cabs_sq_acf_abs_sq (
        .clk_i  ( clk_i  ),
        .rstn_i ( rstn_i ),
        .X_i    ( acf_raw_re_shift ),
        .Y_i    ( acf_raw_im_shift ),
        .Z_o    ( acf_abs_sq )
    );

//// calculate the threshold = 0.75 * (Current Energy)
    // calculate threshold in 2 + SQ_PIPE cc to latency match cmp_abs_sq (square, SQ_PIPE stages, threshold)
    logic signed [DECISION_WIDTH-1:0] energy_sq_r;
    logic [SQ_PIPE-1:0][DECISION_WIDTH-1:0] energy_sq_pipe;
    logic signed [DECISION_WIDTH-1:0] energy_sq_last;
    logic signed [DECISION_WIDTH-1:0] threshold_r;
    assign energy_sq_last = energy_sq_pipe[SQ_PIPE-1];
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            energy_sq_r    <= 'd0;
            energy_sq_pipe <= '0;
            threshold_r    <= 'd0;
        end else begin
            energy_sq_r       <= energy_shift * energy_shift;
            energy_sq_pipe[0] <= energy_sq_r;
            for (int i = 1; i < SQ_PIPE; i++) begin
                energy_sq_pipe[i] <= energy_sq_pipe[i-1];
            end
            threshold_r       <= (energy_sq_last - (energy_sq_last >>> 2));
        end
    end

//// EMA for tracking the Energy/Noise Floor
    logic signed [35:0] floor_r;
    logic signed [35:0] diff;
    // 10 for 20MSPs, might need to change this if f_s changes
    localparam int ALPHA = 10;

    assign diff = energy_in_r - floor_r;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            floor_r <= 36'd0;
        end else begin
            if (~floor_stop_i & IQ_valid_i) begin
                floor_r <= floor_r + (diff >>> ALPHA);
            end
        end
    end

//// Decision Metric (Propose if this block thinks the STF is here)
    logic stf_det_r, acf_above_threshold, acf_above_threshold_r, above_energy_floor;
    assign acf_above_threshold = (acf_abs_sq > threshold_r);   // registered below: the 73-bit compare gets its own cycle
    assign above_energy_floor = (energy_in_r > floor_r);

    logic [DEC_LAT-1:0] above_energy_floor_dNr; // latency matched to acf_above_threshold_r (DEC_LAT cc)

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            stf_det_r <= 1'd0;
            acf_above_threshold_r  <= 1'b0;
            above_energy_floor_dNr <= '0;
        end else begin
            acf_above_threshold_r  <= acf_above_threshold;
            stf_det_r              <= acf_above_threshold_r & above_energy_floor_dNr[DEC_LAT-1];
            above_energy_floor_dNr <= {above_energy_floor_dNr[DEC_LAT-2:0], above_energy_floor};
        end
    end

    assign stf_proposed_o = stf_det_r;

endmodule : stf_decision

`default_nettype wire
