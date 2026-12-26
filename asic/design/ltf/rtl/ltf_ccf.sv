`timescale 1ns/1ps
`default_nettype none

module ltf_ccf (
    input wire clk_i,
    input wire rstn_i,

    // Derotated IQ Stream from CFO Coarse
    input wire signed [15:0] I_i,
    input wire signed [15:0] Q_i,
    input wire               IQ_valid_i,

    // Correlation c[n], 23-bit per part, valid 7 cc after IQ_valid_i
    output wire signed [22:0] ccf_re_o,
    output wire signed [22:0] ccf_im_o,
    output wire               ccf_valid_o,

    // Metric outputs, all aligned, valid 11 cc after IQ_valid_i
    output wire        [46:0] mag_sq_o,        // |c|^2
    output wire        [38:0] energy_o,        // E64 for the same window
    output wire               above_o,         // |c|^2 > 63*E64  (metric > 0.5)
    output wire               metric_valid_o
);

/// 64 long delay line (d[0] = newest sample, d[63] = oldest)
    localparam int NUM_DELAY_STAGES = 64;
    logic signed [15:0] I_delay_r [NUM_DELAY_STAGES];
    logic signed [15:0] Q_delay_r [NUM_DELAY_STAGES];

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            for (int i = 0; i < NUM_DELAY_STAGES; i++) begin
                I_delay_r[i] <= '0;
                Q_delay_r[i] <= '0;
            end
        end else begin
            if (IQ_valid_i) begin
                I_delay_r[0] <= I_i;
                Q_delay_r[0] <= Q_i;
                for (int i = 1 ; i < NUM_DELAY_STAGES ; i++) begin
                    I_delay_r[i] <= I_delay_r[i-1];
                    Q_delay_r[i] <= Q_delay_r[i-1];
                end
            end
        end
    end

/// Known LTF Pattern (bit k = coefficient k, k = 0 is the first LTF sample transmitted)
    localparam logic [63:0] SIGN_RE_POS  = 64'b01111001_11011011_10011000_00100110_11001000_00110011_10110111_00111101;  // 1: Re(s[k]) = +1, 0: -1
    localparam logic [63:0] SIGN_IM_POS  = 64'b11001111_01111011_00000011_11100000_11110000_01111110_01000010_00011000;  // 1: Im(s[k]) = +1, 0: -1
    localparam logic [63:0] SIGN_IM_ZERO = 64'b00000000_00000000_00000000_00000001_00000000_00000000_00000000_00000001;  // 1: Im(s[k]) = 0 (k = 0, 32)

/// Cross Correlator (Per Tap Terms): y * conj(s) = (sr*yr + si*yi) + j(sr*yi - si*yr)
    logic signed [16:0] re_tap_terms [NUM_DELAY_STAGES];
    logic signed [16:0] im_tap_terms [NUM_DELAY_STAGES];

    genvar k;
    generate for (k = 0; k < NUM_DELAY_STAGES; k++) begin : gen_per_tap_terms
        logic signed [16:0] y_re, y_im;                     // sign-extended so negation can't overflow
        logic signed [16:0] sr_yr, sr_yi, si_yr, si_yi;
        assign y_re  = 17'(I_delay_r[NUM_DELAY_STAGES-1-k]);  // coefficient k pairs with tap 63-k
        assign y_im  = 17'(Q_delay_r[NUM_DELAY_STAGES-1-k]);
        assign sr_yr = SIGN_RE_POS[k]  ? y_re : -y_re;
        assign sr_yi = SIGN_RE_POS[k]  ? y_im : -y_im;
        assign si_yi = SIGN_IM_ZERO[k] ? 17'sd0 : (SIGN_IM_POS[k] ? y_im : -y_im);
        assign si_yr = SIGN_IM_ZERO[k] ? 17'sd0 : (SIGN_IM_POS[k] ? y_re : -y_re);
        assign re_tap_terms[k] = sr_yr + si_yi;
        assign im_tap_terms[k] = sr_yi - si_yr;
    end
    endgenerate

    // flop re_tap_terms and im_tap_terms to close timing
    logic signed [16:0] re_tap_terms_d1r [NUM_DELAY_STAGES];
    logic signed [16:0] im_tap_terms_d1r [NUM_DELAY_STAGES];
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            // W verilog behaviour!!!
            for (int i = 0 ; i < NUM_DELAY_STAGES ; i++) begin
                re_tap_terms_d1r[i] <= '0;
                im_tap_terms_d1r[i] <= '0;
            end
        end else begin
            re_tap_terms_d1r <= re_tap_terms;
            im_tap_terms_d1r <= im_tap_terms;
        end
    end

/// Adder Trees for summing all the per tap terms, we have 6 stages here
    // The delay line updates on the edge where IQ_valid_i is high, so the new taps (and the
    // combinational tap terms) are ready one cycle later: delay valid by one before the trees.
    logic terms_valid_r, terms_valid_d1r;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            terms_valid_r   <= 1'b0;
            terms_valid_d1r <= 1'b0;
        end else begin
            terms_valid_r   <= IQ_valid_i;
            terms_valid_d1r <= terms_valid_r;
        end
    end

    logic ccf_valid_re, ccf_valid_im;   // identical; only one is used

    adder_tree #(
        .N    ( NUM_DELAY_STAGES ),
        .IN_W ( 17               )
    ) I_adder_tree_re (
        .clk_i   ( clk_i         ),
        .rstn_i  ( rstn_i        ),
        .in_i    ( re_tap_terms_d1r  ),
        .valid_i ( terms_valid_d1r ),
        .sum_o   ( ccf_re_o      ),
        .valid_o ( ccf_valid_re  )
    );

    adder_tree #(
        .N    ( NUM_DELAY_STAGES ),
        .IN_W ( 17               )
    ) I_adder_tree_im (
        .clk_i   ( clk_i         ),
        .rstn_i  ( rstn_i        ),
        .in_i    ( im_tap_terms_d1r  ),
        .valid_i ( terms_valid_d1r ),
        .sum_o   ( ccf_im_o      ),
        .valid_o ( ccf_valid_im  )
    );

    assign ccf_valid_o = ccf_valid_re;   // t+7

/// Sliding Window Energy: E64 <= E64 + |y[n]|^2 - |y[n-64]|^2
    // On the IQ_valid_i cycle, I_i is y[n] and I_delay_r[63] is still y[n-64] (it shifts out on
    // this edge), so both squares start together and are valid 2 cc later (cmp_abs_sq latency).
    logic [32:0] y_abs_sq, y_d64_abs_sq;

    cmp_abs_sq #(
        .INPUT_WIDTH ( 16 ),
        .EXTRA_PIPE  ( 0  )
    ) I_cmp_abs_sq_d0 (
        .clk_i  ( clk_i    ),
        .rstn_i ( rstn_i   ),
        .X_i    ( I_i      ),
        .Y_i    ( Q_i      ),
        .Z_o    ( y_abs_sq )
    );

    cmp_abs_sq #(
        .INPUT_WIDTH ( 16 ),
        .EXTRA_PIPE  ( 0  )
    ) I_cmp_abs_sq_y_d64 (
        .clk_i  ( clk_i                        ),
        .rstn_i ( rstn_i                       ),
        .X_i    ( I_delay_r[NUM_DELAY_STAGES-1] ),
        .Y_i    ( Q_delay_r[NUM_DELAY_STAGES-1] ),
        .Z_o    ( y_d64_abs_sq                 )
    );

    // 64 terms of up to 33 bits -> 39 bits. Unsigned is fine: the total never goes negative and
    // any wrap inside (+new - old) cancels modulo 2^39.
    localparam int E_W = 33 + 6;
    // E64 is current from t+3; delay it to meet each later pipeline stage of the correlation. Add an extra 1 due to extra timing flop for re/im tap terms
    localparam int E_DLY = 8;           // t+3 -> t+10 (when |c|^2 is valid)

    logic [1:0]                  IQ_valid_dNr;
    logic [E_W-1:0]              energy_r;
    logic [E_DLY-1:0][E_W-1:0]   energy_dly_r;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            IQ_valid_dNr <= '0;
            energy_r     <= '0;
            energy_dly_r <= '0;
        end else begin
            IQ_valid_dNr <= {IQ_valid_dNr[0], IQ_valid_i};
            if (IQ_valid_dNr[1]) begin                          // squares valid 2 cc after IQ_valid
                energy_r <= energy_r + E_W'(y_abs_sq) - E_W'(y_d64_abs_sq);
            end
            energy_dly_r <= {energy_dly_r[E_DLY-2:0], energy_r}; // every clock (pure latency match)
        end
    end

/// |c|^2 = ccf_re^2 + ccf_im^2  (3 cc: one extra stage for the 23x23 squares at 150 MHz)
    localparam int MAG_PIPE = 1;
    localparam int MAG_LAT  = 2 + MAG_PIPE;
    logic [46:0] mag_sq_d2r, mag_sq_d1r, mag_sq;
    logic [48:0] mag_sq_sum;
    cmp_abs_sq #(
        .INPUT_WIDTH ( 23       ),
        .EXTRA_PIPE  ( MAG_PIPE )
    ) I_cmp_abs_sq_ccf (
        .clk_i  ( clk_i    ),
        .rstn_i ( rstn_i   ),
        .X_i    ( ccf_re_o ),
        .Y_i    ( ccf_im_o ),
        .Z_o    ( mag_sq   )
    );


    logic [MAG_LAT-1:0] mag_valid_dNr;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) mag_valid_dNr <= '0;
        else         mag_valid_dNr <= {mag_valid_dNr[MAG_LAT-2:0], ccf_valid_o};
    end
    logic           mag_valid;
    logic [E_W-1:0] energy_at_mag;
    assign mag_valid     = mag_valid_dNr[MAG_LAT-1];      // t+10
    assign energy_at_mag = energy_dly_r[E_DLY-1];         // E64 for the same window

/// sum together the last 3 mag_sq samples. This allows us to detect LTF even if the energy is smeared.
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if(~rstn_i) begin
            mag_sq_d1r     <= 47'd0;
            mag_sq_d2r     <= 47'd0;
            mag_sq_sum     <= 49'd0;
        end else begin
            if (mag_valid) begin
                mag_sq_d1r <= mag_sq;
                mag_sq_d2r <= mag_sq_d1r;
                mag_sq_sum <= mag_sq + mag_sq_d1r + mag_sq_d2r;
            end
        end
    end

    logic           sum_valid_r;
    logic [46:0]    mag_sq_r;
    logic [E_W-1:0] energy_r2;

    logic [46:0] thresh;
    assign thresh = (47'(energy_r2) << 6) - 47'(energy_r2);

    logic           above_r, metric_valid_r;
    logic [46:0]    mag_sq_r2;
    logic [E_W-1:0] energy_r3;

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            sum_valid_r    <= 1'b0;
            mag_sq_r       <= '0;
            energy_r2      <= '0;
            above_r        <= 1'b0;
            metric_valid_r <= 1'b0;
            mag_sq_r2      <= '0;
            energy_r3      <= '0;
        end else begin
            // t+11
            sum_valid_r    <= mag_valid;
            mag_sq_r       <= mag_sq;
            energy_r2      <= energy_at_mag;
            // t+12
            above_r        <= sum_valid_r & (mag_sq_sum > thresh);
            metric_valid_r <= sum_valid_r;
            mag_sq_r2      <= mag_sq_r;
            energy_r3      <= energy_r2;
        end
    end

    assign above_o        = above_r;          // t+12
    assign metric_valid_o = metric_valid_r;
    assign mag_sq_o       = mag_sq_r2;        // single-sample |c|^2, not the sum
    assign energy_o       = energy_r3;


endmodule : ltf_ccf

`default_nettype wire
