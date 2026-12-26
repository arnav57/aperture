`timescale 1ns/1ps
`default_nettype none

// 64 x 32 deep RAM (dual port)

module fft_buf (
    input  wire clk_i,

    // dual port read
    output wire [35:0] rd0_data_o,
    output wire [35:0] rd1_data_o,

    // dual port write
    input  wire        wr0_en_i,
    input  wire [35:0] wr0_data_i,
    input  wire        wr1_en_i,
    input  wire [35:0] wr1_data_i,

    input wire [5:0]   addr0_i,
    input wire [5:0]   addr1_i
);

    localparam int BUFFER_LENGTH = 64;
    localparam int BUFFER_DEPTH  = 36;
    logic [BUFFER_DEPTH-1:0] mem_r [BUFFER_LENGTH-1:0];
    logic [BUFFER_DEPTH-1:0] rd0_data_r, rd1_data_r;

// Dual Port Writing
// wont work with always_ff, use regular always here.
    always @(posedge clk_i) begin
        if (wr0_en_i) begin
            mem_r[addr0_i] <= wr0_data_i;
            rd0_data_r     <= wr0_data_i;
        end else begin
            rd0_data_r     <= mem_r[addr0_i];
        end
    end

    always @(posedge clk_i) begin
        if (wr1_en_i) begin
            mem_r[addr1_i] <= wr1_data_i;
            rd1_data_r     <= wr1_data_i;
        end else begin
            rd1_data_r     <= mem_r[addr1_i];
        end
    end


    assign rd0_data_o = rd0_data_r;
    assign rd1_data_o = rd1_data_r;

endmodule : fft_buf

`default_nettype wire
