`timescale 1ns/1ps
`default_nettype none

module fft_butterfly #(
    parameter int INPUT_WIDTH = 18
) (
    input wire clk_i,
    input wire rstn_i,

    // a is one IQ pair
    input wire signed [INPUT_WIDTH-1:0] A_re_i,
    input wire signed [INPUT_WIDTH-1:0] A_im_i,

    // b is another IQ pair
    input wire signed [INPUT_WIDTH-1:0] B_re_i,
    input wire signed [INPUT_WIDTH-1:0] B_im_i,

    // Twiddle amount
    input wire signed [INPUT_WIDTH-1:0] W_re_i,
    input wire signed [INPUT_WIDTH-1:0] W_im_i,

    // output 1 = (a + bW) / 2
    output wire signed [INPUT_WIDTH-1:0] X_re_o,
    output wire signed [INPUT_WIDTH-1:0] X_im_o,

    // output 2 = (a - bW) / 2
    output wire signed [INPUT_WIDTH-1:0] Y_re_o,
    output wire signed [INPUT_WIDTH-1:0] Y_im_o

);

// flop B and W for timing purposes, fft_buf is BRAM, which is apparently slow
    logic signed [INPUT_WIDTH-1:0] B_re_d1r, B_im_d1r, W_re_d1r, W_im_d1r;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            B_re_d1r <= INPUT_WIDTH'(0);
            B_im_d1r <= INPUT_WIDTH'(0);
            W_re_d1r <= INPUT_WIDTH'(0);
            W_im_d1r <= INPUT_WIDTH'(0);
        end else begin
            B_re_d1r <= B_re_i;
            B_im_d1r <= B_im_i;
            W_re_d1r <= W_re_i;
            W_im_d1r <= W_im_i;
        end
    end


// compute t = B * W. This takes 3 cc
    logic signed [2*INPUT_WIDTH:0] t_re, t_im;
    cmp_mul #(
        .INPUT_WIDTH(INPUT_WIDTH),
        .CONJ_CD    (0)
     ) cmp_mul (
    	.clk_i (clk_i),
    	.rstn_i(rstn_i),
    	.a_i   (B_re_d1r),
    	.b_i   (B_im_d1r),
    	.c_i   (W_re_d1r),
    	.d_i   (W_im_d1r),
    	.x_o   (t_re),
    	.y_o   (t_im)
    );

// scale down t
    localparam int W_SCALE = 14;
    localparam int HALF = 1 << (W_SCALE - 1);

    logic signed [2*INPUT_WIDTH:0] t_re_rounded, t_im_rounded;
    logic signed [INPUT_WIDTH:0] t_re_scaled, t_im_scaled;

    assign t_re_rounded = t_re + HALF;
    assign t_im_rounded = t_im + HALF;
    assign t_re_scaled = t_re_rounded >>> W_SCALE;
    assign t_im_scaled = t_im_rounded >>> W_SCALE;



// latency match the A bus (delay it by 4 cc)
    logic signed [INPUT_WIDTH-1:0] A_re_d1r, A_re_d2r, A_re_d3r, A_re_d4r, A_im_d1r, A_im_d2r, A_im_d3r, A_im_d4r;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            A_re_d1r <= 'd0;
            A_re_d2r <= 'd0;
            A_re_d3r <= 'd0;
            A_re_d4r <= 'd0;
            A_im_d1r <= 'd0;
            A_im_d2r <= 'd0;
            A_im_d3r <= 'd0;
            A_im_d4r <= 'd0;
        end else begin
            A_re_d1r <= A_re_i;
            A_re_d2r <= A_re_d1r;
            A_re_d3r <= A_re_d2r;
            A_re_d4r <= A_re_d3r;
            A_im_d1r <= A_im_i;
            A_im_d2r <= A_im_d1r;
            A_im_d3r <= A_im_d2r;
            A_im_d4r <= A_im_d3r;
        end
    end


// actual math for the outputs X and Y
    logic signed [INPUT_WIDTH+1:0] x_re, y_re, x_im, y_im;
    always_ff @(posedge clk_i, negedge rstn_i) begin
    	if (~rstn_i) begin
             x_re <= 'd0;
             y_re <= 'd0;
             x_im <= 'd0;
             y_im <= 'd0;
        end else begin
            x_re <= A_re_d4r + t_re_scaled;
            x_im <= A_im_d4r + t_im_scaled;

            y_re <= A_re_d4r - t_re_scaled;
            y_im <= A_im_d4r - t_im_scaled;
        end
    end

// Top level assigments
    assign X_re_o = (x_re + 1) >>> 1;
    assign X_im_o = (x_im + 1) >>> 1;

    assign Y_re_o = (y_re + 1) >>> 1;
    assign Y_im_o = (y_im + 1) >>> 1;

endmodule : fft_butterfly

`default_nettype wire
