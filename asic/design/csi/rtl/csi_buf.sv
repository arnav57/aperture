`timescale 1ns/1ps
`default_nettype none

module csi_buf (
    input wire clk_i,

    input wire  [5:0]  rd_addr_i,
    output wire [63:0] rd_data_o,

    input wire [5:0]  wr_addr_i,
    input wire [63:0] wr_data_i,
    input wire        wr_en_i

);

    localparam int BUFFER_WIDTH  = 64;
    localparam int BUFFER_LENGTH = 52;

    logic [BUFFER_WIDTH-1:0] mem_r [BUFFER_LENGTH-1:0];

    logic [63:0] rd_data_r;
    always_ff @(posedge clk_i) begin
        if (wr_en_i) begin
            mem_r[wr_addr_i] <= wr_data_i;
        end
        rd_data_r <= mem_r[rd_addr_i];
    end

    assign rd_data_o = rd_data_r;


endmodule : csi_buf

`default_nettype wire
