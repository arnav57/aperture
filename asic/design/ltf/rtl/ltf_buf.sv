`timescale 1ns/1ps
`default_nettype none

/// 256 long * 32 wide circular buffer that lets us store and readback exactly the LTS0/1 transmissions

module ltf_buf (
    input wire clk_i,
    input wire rstn_i,

    // IQ write bus (auto-addressed)
    input wire signed [15:0] I_i,
    input wire signed [15:0] Q_i,
    input wire               IQ_valid_i,

    // read bus (externally addressed)
    input wire  [7:0]        rd_ptr_i,
    output wire [31:0]       rd_data_o
);

// cleanliness
    localparam int BUFFER_LENGTH = 256;                   // twice the LTS0/1 combined width of 128
    localparam int BUFFER_WIDTH  = 32;                    // each slot stores 2x INT16 (I and Q)
    localparam int POINTER_WIDTH = $clog2(BUFFER_LENGTH); // dont really need to explain this one

// create the buffer storage + write pointer
    logic [BUFFER_WIDTH-1:0] mem_r [BUFFER_LENGTH-1:0];
    logic [POINTER_WIDTH-1:0] wr_ptr_r;

// write logic
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            wr_ptr_r <= 8'd0;
        end else begin
            if (IQ_valid_i) begin
                wr_ptr_r        <= wr_ptr_r + 8'd1;
            end
        end
    end

// for BRAM we avoid using mem_r in a procedural block with reset in it at all
    logic [31:0] rd_data_r;
    always_ff @(posedge clk_i) begin
    	if (IQ_valid_i) begin
            mem_r[wr_ptr_r] <= { I_i , Q_i };
        end
        rd_data_r <=mem_r[rd_ptr_i];
    end

    assign rd_data_o = rd_data_r;

endmodule : ltf_buf

`default_nettype wire
