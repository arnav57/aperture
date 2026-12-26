`timescale 1ns/1ps
`default_nettype none

module fft_address (
    input wire [2:0] round_idx_i,
    input wire [4:0] butterfly_idx_i,

    output wire [5:0] a_addr_o,
    output wire [5:0] b_addr_o,
    output wire [4:0] w_addr_o
);

    localparam bit A_CONST = 0;
    localparam bit B_CONST = 1;

    logic [5:0] a_addr, b_addr;
    logic [4:0] w_addr;

// just a case statement going through every mapping of (round, butterfly_idx) to (addr_a, addr_b, and addr_w)
    always_comb begin
    	case (round_idx_i)

    	    (3'd0): begin
    			a_addr = {butterfly_idx_i, A_CONST};
    			b_addr = {butterfly_idx_i, B_CONST};
    			w_addr = 5'd0;
    		end

    		(3'd1): begin
                a_addr = {butterfly_idx_i[4:1], A_CONST, butterfly_idx_i[0]};
    		    b_addr = {butterfly_idx_i[4:1], B_CONST, butterfly_idx_i[0]};
    			w_addr = 5'(butterfly_idx_i[0]) << 4;
    		end

    		(3'd2): begin
                a_addr = {butterfly_idx_i[4:2], A_CONST, butterfly_idx_i[1:0]};
    		    b_addr = {butterfly_idx_i[4:2], B_CONST, butterfly_idx_i[1:0]};
    			w_addr = 5'(butterfly_idx_i[1:0]) << 3;
    		end

    		(3'd3): begin
                a_addr = {butterfly_idx_i[4:3], A_CONST, butterfly_idx_i[2:0]};
    		    b_addr = {butterfly_idx_i[4:3], B_CONST, butterfly_idx_i[2:0]};
    			w_addr = 5'(butterfly_idx_i[2:0]) << 2;
    		end

    		(3'd4): begin
                a_addr = {butterfly_idx_i[4], A_CONST, butterfly_idx_i[3:0]};
    		    b_addr = {butterfly_idx_i[4], B_CONST, butterfly_idx_i[3:0]};
    			w_addr = 5'(butterfly_idx_i[3:0]) << 1;
    		end

    		(3'd5): begin
    		    a_addr = {A_CONST, butterfly_idx_i};
    		    b_addr = {B_CONST, butterfly_idx_i};
    			w_addr = butterfly_idx_i;
    		end

    		default: begin
        		a_addr = {butterfly_idx_i, A_CONST};
        		b_addr = {butterfly_idx_i, B_CONST};
                w_addr = 5'd0;
    		end

    	endcase
    end

// Top level assignments
    assign a_addr_o = a_addr;
    assign b_addr_o = b_addr;
    assign w_addr_o = w_addr;

endmodule : fft_address

`default_nettype wire
