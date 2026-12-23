`timescale 1ns/1ps
`default_nettype none

// Pipelined binary adder tree: sums N signed inputs, one register stage per level.
// Latency = $clog2(N) cycles. N must be a power of two.
module adder_tree #(
    parameter int N    = 64,
    parameter int IN_W = 17,
    // dervied params
    parameter int LVLS  = $clog2(N),
    parameter int OUT_W = IN_W + LVLS     // each level of pairwise adds grows the width by 1 bit
) (
    input  wire                     clk_i,
    input  wire                     rstn_i,
    input  wire signed [IN_W-1:0]   in_i [N],
    input  wire                     valid_i,
    output wire signed [OUT_W-1:0]  sum_o,
    output wire                     valid_o
);
    // g_lvl[l].v holds the N >> l partial sums of level l (level 0 = the inputs)
    genvar l;
    generate for (l = 0; l <= LVLS; l++) begin : g_lvl
        localparam int CNT = N >> l;
        localparam int W   = IN_W + l;
        logic signed [W-1:0] v [CNT];

        if (l == 0) begin : g_in
            always_comb begin
                for (int k = 0; k < CNT; k++) v[k] = in_i[k];
            end
        end else begin : g_add
            always_ff @(posedge clk_i, negedge rstn_i) begin
                if (~rstn_i) begin
                    for (int k = 0; k < CNT; k++) v[k] <= '0;
                end else begin
                    // operands are W-1 bits; signed context sign-extends them to W before adding
                    for (int k = 0; k < CNT; k++) v[k] <= g_lvl[l-1].v[2*k] + g_lvl[l-1].v[2*k+1];
                end
            end
        end
    end
    endgenerate

    // valid travels alongside the data, one register per level
    logic [LVLS-1:0] valid_dNr;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) valid_dNr <= '0;
        else         valid_dNr <= {valid_dNr[LVLS-2:0], valid_i};
    end

    assign sum_o   = g_lvl[LVLS].v[0];
    assign valid_o = valid_dNr[LVLS-1];
endmodule : adder_tree

`default_nettype wire
