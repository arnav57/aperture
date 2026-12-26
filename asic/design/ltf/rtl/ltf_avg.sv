`timescale 1ns/1ps
`default_nettype none

module ltf_avg (
    input wire clk_i,
    input wire rstn_i,

    // from ltf_ccf & ltf_samp
    input wire [15:0] lts1_end_i,
    input wire        ltf_found_i,

    // to/from ltf_buf
    input wire [31:0] rd_data_i,
    output wire [7:0] rd_addr_o,

    // to fft_ctrl
    output wire ltf_averaged_o,
    input  wire [5:0]  rd_addr_i,
    output wire [31:0] rd_data_o
);


// derive the safe satrt address of LTS0.
    localparam int LTF_PUSHBACK      = 5;
    localparam int LTF_SAMPLE_LENGTH = 128;
    localparam int LTF_BUFFER_LENGTH = 256;
    localparam int LTS1_TO_LTS0_DELTA = LTF_PUSHBACK + LTF_SAMPLE_LENGTH - 1;

    logic [7:0] start_address;
    assign start_address = (lts1_end_i - LTS1_TO_LTS0_DELTA) % LTF_BUFFER_LENGTH;

// define two buffers, one for LTS0. Also one for the final averaged result
    localparam int LTS_SAMPLE_LENGTH = 64;
    logic signed [31:0] lts0_buf_r [LTS_SAMPLE_LENGTH-1:0];
    logic signed [31:0] avg_buf_r  [LTS_SAMPLE_LENGTH-1:0];

// moving things from circular buffer to the 2 buffers above. We do this FSM style :)
    typedef enum logic [1:0] {
        IDLE,       // 2'd0
        WAIT,       // 2'd1
        READ_LTS,   // 2'd2
        DONE        // 2'd3
    } e_ltf_avg_st;
    e_ltf_avg_st avg_st_r;

    logic done_r;
    logic [7:0] rd_addr_r;
    logic [6:0] cnt_r;

    logic route_to_lts0_buf;
    assign route_to_lts0_buf = ( cnt_r >= 0 && cnt_r <= 63 );

    // Averaging takes 2 cc: (1) read lts0_buf_r into a flop, with rd_data_i, the write index and the
    // write enable delayed to match, then (2) add, shift and write avg_buf_r.
    // The last write lands on the same edge that sets done_r.
    logic               lts0_wr_en;
    logic               avg_wr_en_d1r;
    logic [5:0]         avg_wr_idx_d1r;
    logic signed [31:0] lts0_rd_r;
    logic signed [31:0] rd_data_d1r;
    assign lts0_wr_en = (avg_st_r == READ_LTS) && route_to_lts0_buf;

    // make averaging readable
    logic signed [16:0] I_sum, Q_sum;
    logic signed [15:0] I_avg, Q_avg;

    //// need $signed(.) here because part-select is always unsigned
    assign I_sum = $signed(lts0_rd_r[31:16]) + $signed(rd_data_d1r[31:16]);
    assign Q_sum = $signed(lts0_rd_r[15:0])  + $signed(rd_data_d1r[15:0]);
    assign I_avg = I_sum >>> 1;
    assign Q_avg = Q_sum >>> 1;

    // no reset in here, so both buffers can map to BRAM.
    // cnt_r[5:0] is the slot in both halves: LTS0 is cnt 0..63, LTS1 is cnt 64..127
    always_ff @(posedge clk_i) begin
        if (lts0_wr_en) begin
            lts0_buf_r[cnt_r[5:0]] <= rd_data_i;
        end
        lts0_rd_r      <= lts0_buf_r[cnt_r[5:0]];
        rd_data_d1r    <= rd_data_i;
        avg_wr_idx_d1r <= cnt_r[5:0];

        if (avg_wr_en_d1r) begin
            avg_buf_r[avg_wr_idx_d1r] <= { I_avg, Q_avg };
        end
    end

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            avg_wr_en_d1r <= 1'b0;
        end else begin
            avg_wr_en_d1r <= (avg_st_r == READ_LTS) && ~route_to_lts0_buf;
        end
    end

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            avg_st_r   <= IDLE;
            rd_addr_r  <= 8'd0;
            cnt_r      <= 7'd0;
            done_r     <= 1'd0;
        end else begin
            unique case (avg_st_r)

                IDLE: begin
                    done_r <= 1'b0;
                    if (ltf_found_i) begin
                        avg_st_r  <= WAIT;
                        rd_addr_r <= start_address;
                    end
                end

                WAIT: begin
                    rd_addr_r <= rd_addr_r + 8'd1;
                    avg_st_r  <= READ_LTS;
                end

                READ_LTS: begin
                    // read up to 128 samples
                    if ( cnt_r < LTF_SAMPLE_LENGTH - 1 ) begin
                        rd_addr_r <= rd_addr_r + 8'd1;
                        cnt_r     <= cnt_r + 7'd1;
                    end else begin
                        avg_st_r <= DONE;
                    end
                end

                DONE: begin
                    avg_st_r <= IDLE;
                    done_r   <= 1'b1;
                    cnt_r    <= 7'b0;
                end

            endcase
        end
    end

// Read operation
    logic [31:0] rd_data_r;
    always_ff @(posedge clk_i) begin
        rd_data_r <= avg_buf_r[rd_addr_i];
    end

    assign ltf_averaged_o = done_r;
    assign rd_addr_o      = rd_addr_r;
    assign rd_data_o      = rd_data_r;

endmodule : ltf_avg

`default_nettype wire
