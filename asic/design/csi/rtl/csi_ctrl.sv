`timescale 1ns/1ps
`default_nettype none

module csi_ctrl (
    input wire clk_i,
    input wire rstn_i,

    // trigger
    input wire fft_done_i,

    // status
    output wire csi_done_o,

    // to fft_buf
    input wire  [35:0] fft_rd_data_i,
    output wire [5:0]  fft_rd_addr_o,

    // to csi_buf
    output wire [5:0]  csi_wr_addr_o,
    output wire [63:0] csi_wr_data_o,
    output wire        csi_wr_en_o
);

// Add flops for timing
    logic [35:0] fft_rd_data_d1r;
    logic [5:0]  csi_wr_addr_d1r;
    logic        csi_wr_en_d1r, csi_done_d1r;

// sign extend the I and Q values to be 32 wide each.
    logic signed [31:0] csi_i, csi_q;
    assign csi_i = { {14{fft_rd_data_d1r[35]}}, fft_rd_data_d1r[35:18] };
    assign csi_q = { {14{fft_rd_data_d1r[17]}}, fft_rd_data_d1r[17:0]  };

// perform the correct negation
    localparam logic [0:51] LTF_NEG = { 26'b0011_0010_1000_0001_1001_0100_00,
                                        26'b0110_0101_0111_1100_1101_0100_00 };
    logic flip;
    assign flip = LTF_NEG[csi_wr_addr_o];

// copy FSM
    typedef enum logic {
        IDLE,
        READ
    } e_csi_st;
    e_csi_st csi_st_r;

    localparam int COUNT_MAX = 52;
    localparam int COUNT_WIDTH = $clog2(COUNT_MAX + 1);
    logic [COUNT_WIDTH-1:0] cnt_r;

    logic csi_done_r;

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            csi_st_r   <= IDLE;
            cnt_r      <= COUNT_WIDTH'(0);
            csi_done_r <= 1'b0;
        end else begin
            unique case(csi_st_r)

                (IDLE): begin
                    csi_done_r <= 1'b0;
                    if (fft_done_i) begin
                        csi_st_r <= READ;
                        cnt_r    <= COUNT_WIDTH'(0);
                    end
                end

                (READ): begin
                    cnt_r <= cnt_r + COUNT_WIDTH'(1);
                    if (cnt_r == COUNT_MAX) begin
                        csi_st_r <= IDLE;
                        csi_done_r <= 1'b1;
                    end
                end

            endcase
        end
    end

// flops for timing
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            fft_rd_data_d1r <= 36'd0;
            csi_wr_addr_d1r <= 6'd0;
            csi_wr_en_d1r   <= 1'd0;
            csi_done_d1r    <= 1'd0;
        end else begin
            fft_rd_data_d1r <= fft_rd_data_i;
            csi_wr_addr_d1r <= cnt_r - COUNT_WIDTH'(1);
            csi_wr_en_d1r   <= (csi_st_r == READ) & (cnt_r != COUNT_WIDTH'(0));
            csi_done_d1r    <= csi_done_r;
        end
    end

// map cnt_r to fft_rd_addr
    logic [5:0] fft_rd_addr;
    always_comb begin
        if (cnt_r <= COUNT_WIDTH'(25) && cnt_r >= COUNT_WIDTH'(0)) begin
            fft_rd_addr = cnt_r + COUNT_WIDTH'(38);
        end else begin
            fft_rd_addr = cnt_r - COUNT_WIDTH'(25);
        end
    end
    assign fft_rd_addr_o = fft_rd_addr;

    assign csi_wr_addr_o = csi_wr_addr_d1r;
    assign csi_done_o    = csi_done_d1r;
    assign csi_wr_en_o   = csi_wr_en_d1r;
    assign csi_wr_data_o = (flip) ? { -csi_i, -csi_q } : { csi_i, csi_q };

endmodule : csi_ctrl

`default_nettype wire
