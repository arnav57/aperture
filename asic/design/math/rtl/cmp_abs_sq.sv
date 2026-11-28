`timescale 1ns/1ps
`default_nettype none


module cmp_abs_sq #(
    parameter INPUT_WIDTH = 16,
    // Extra register stages after the squares (synthesis retimes them into wide, > 18-bit,
    // multipliers). Latency = 2 + EXTRA_PIPE cc. Default 0 keeps the original 2 cc.
    parameter int EXTRA_PIPE = 0
) (
    input wire clk_i,
    input wire rstn_i,

    // input is X + jY
    input wire signed [INPUT_WIDTH-1:0] X_i,
    input wire signed [INPUT_WIDTH-1:0] Y_i,

    // output is Z^2 = X^2 + Y^2
    output wire [2*INPUT_WIDTH:0] Z_o
);

    localparam MUL_WIDTH = 2 * INPUT_WIDTH;
    localparam ADD_WIDTH = MUL_WIDTH + 1;

    logic signed [MUL_WIDTH-1:0] x_sq_r;
    logic signed [MUL_WIDTH-1:0] y_sq_r;
    logic signed [ADD_WIDTH-1:0] abs_sq_r;
    logic signed [MUL_WIDTH-1:0] x_sq_add, y_sq_add;   // operands of the final add
    
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            x_sq_r   <= MUL_WIDTH'(0);
            y_sq_r   <= MUL_WIDTH'(0);
            abs_sq_r <= ADD_WIDTH'(0);
        end else begin
            x_sq_r   <= X_i * X_i;
            y_sq_r   <= Y_i * Y_i;
            abs_sq_r <= x_sq_add + y_sq_add;
        end
    end

    generate
        if (EXTRA_PIPE > 0) begin : g_extra_pipe
            logic [EXTRA_PIPE-1:0][MUL_WIDTH-1:0] x_pipe, y_pipe;
            always_ff @(posedge clk_i, negedge rstn_i) begin
                if (~rstn_i) begin
                    x_pipe <= '0;
                    y_pipe <= '0;
                end else begin
                    x_pipe[0] <= x_sq_r;
                    y_pipe[0] <= y_sq_r;
                    for (int i = 1; i < EXTRA_PIPE; i++) begin
                        x_pipe[i] <= x_pipe[i-1];
                        y_pipe[i] <= y_pipe[i-1];
                    end
                end
            end
            assign x_sq_add = x_pipe[EXTRA_PIPE-1];
            assign y_sq_add = y_pipe[EXTRA_PIPE-1];
        end else begin : g_no_extra_pipe
            assign x_sq_add = x_sq_r;
            assign y_sq_add = y_sq_r;
        end
    endgenerate

    assign Z_o = abs_sq_r;

endmodule : cmp_abs_sq

`default_nettype wire
