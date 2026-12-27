`timescale 1ns/1ps
`default_nettype none

module tx_ctrl (
    input wire clk_i,
    input wire rstn_i,

    /// to/from iris_core
    input  wire        fft_done_i,
    input  wire        csi_done_i,
    input  wire [15:0] cfo_angle_i,
    output wire [5:0]  csi_rd_addr_o,
    input  wire [63:0] csi_rd_data_i,
    output wire        busy_o,

    /// to ethernet
    output wire       hdr_valid_o,
    input  wire       hdr_ready_i,
    // AXI-S i/f
    input wire        tready_i,
    output wire [7:0] tdata_o,
    output wire       tvalid_o,
    output wire       tlast_o
);

/// Packet Counter
    logic [31:0] csi_cnt_r;
    always_ff @(posedge clk_i, negedge rstn_i) begin
    	if (~rstn_i) begin
    	    csi_cnt_r   <= 32'd0;
    	end else begin
    	    if (fft_done_i) begin
    	        csi_cnt_r   <= csi_cnt_r + 32'd1;
    		end
    	end
    end

/// latch cfo + counter value on csi_done
    logic [31:0] cnt_saved_r;
    logic [15:0] angle_saved_r;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            cnt_saved_r <= 32'd0;
            angle_saved_r <= 16'd0;
        end else begin
            if (csi_done_i) begin
                cnt_saved_r   <= csi_cnt_r;
                angle_saved_r <= cfo_angle_i;
            end
        end
    end

/// sender FSM
    typedef enum logic [1:0] {
        IDLE,
        HEADER,
        SEND
    } e_tx_st;
    e_tx_st tx_st_r;

    localparam int MAGIC_NUMBER   = 32'h12345678;
    localparam int BYTES_PER_WORD = 8;
    localparam int MAX_WORDS      = 53;

    localparam int BYTE_CNT_WIDTH = $clog2(BYTES_PER_WORD);
    localparam int WORD_CNT_WIDTH = $clog2(MAX_WORDS + 1);


    logic [BYTE_CNT_WIDTH-1:0] byte_cnt_r;
    logic [WORD_CNT_WIDTH-1:0] word_cnt_r;
    logic on_last_byte;
    assign on_last_byte = (byte_cnt_r == 3'd7) & (word_cnt_r == MAX_WORDS);

    logic [63:0] shift_r, next_word;
    assign next_word = (word_cnt_r == WORD_CNT_WIDTH'(0)) ? { angle_saved_r, 48'd0 } : csi_rd_data_i;

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            tx_st_r     <= IDLE;
            byte_cnt_r  <= BYTE_CNT_WIDTH'(0);
            word_cnt_r  <= WORD_CNT_WIDTH'(0);
            shift_r     <= 64'd0;
        end else begin
            case(tx_st_r)

                (IDLE): begin
                    if (csi_done_i) begin
                        tx_st_r <= HEADER;
                    end
                end

                // ask ethernet to open a packet
                (HEADER): begin
                    if (hdr_ready_i) begin
                        tx_st_r    <= SEND;
                        shift_r    <= {MAGIC_NUMBER, cnt_saved_r}; // when ethernet accepts header, fill in word 0
                    end
                end

                // push out 432B over AXI-S
                (SEND): begin
                    if (tready_i) begin
                        byte_cnt_r <= byte_cnt_r + BYTE_CNT_WIDTH'(1);
                        shift_r    <= shift_r << 8;

                        if (byte_cnt_r == BYTES_PER_WORD - 1) begin
                            word_cnt_r <= word_cnt_r + WORD_CNT_WIDTH'(1);
                            shift_r    <= next_word;
                        end

                        if (on_last_byte) begin
                            tx_st_r <= IDLE;
                            byte_cnt_r <= BYTE_CNT_WIDTH'(0);
                            word_cnt_r <= WORD_CNT_WIDTH'(0);
                        end
                    end
                end

                default: begin
                    tx_st_r <= IDLE;
                end

            endcase
        end
    end

/// Top level assignments
    assign busy_o = (tx_st_r != IDLE);
    assign hdr_valid_o = (tx_st_r == HEADER);
    assign tvalid_o = (tx_st_r == SEND);
    assign tlast_o = (tx_st_r == SEND) & on_last_byte;
    assign csi_rd_addr_o = word_cnt_r - WORD_CNT_WIDTH'(1);
    assign tdata_o = shift_r[63:56];

endmodule : tx_ctrl

`default_nettype wire
