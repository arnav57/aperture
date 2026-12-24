`timescale 1ns/1ps
`default_nettype none

module ltf_samp (
    input wire          clk_i,
    input wire          rstn_i,

    input wire          stf_det_i,

    input wire          ccf_metric_valid_i,
    input wire          ccf_above_i,

    output wire         ltf_found_o,
    output wire         ltf_miss_o,
    output wire [15:0]  lts0_end_o,
    output wire [15:0]  lts1_end_o
);

    localparam int CNT_WIDTH = 16;
    logic [CNT_WIDTH-1:0] sample_cnt_r;
    logic lts_miss_r, lts_found_r;

// Sample Counter
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            sample_cnt_r <= CNT_WIDTH'(0);
        end else begin
            if (ccf_metric_valid_i) begin
               sample_cnt_r <= sample_cnt_r + CNT_WIDTH'(1);
            end
        end
    end

    typedef enum logic [1:0] {
        IDLE,       // 2'd0
        SEARCH_LTS0,// 2'd1
        SEARCH_LTS1 // 2'd2
    } e_lts_st;
    e_lts_st lts_st_r;

    logic [CNT_WIDTH-1:0] packet_idx_r;

    localparam unsigned SEARCH_WINDOW_MIN = 150;
    localparam unsigned SEARCH_WINDOW_MAX = 300;
    logic [CNT_WIDTH-1:0] packet_delta;
    assign packet_delta = sample_cnt_r - packet_idx_r;

    logic within_search_window;
    assign within_search_window = (packet_delta >= SEARCH_WINDOW_MIN) && (packet_delta <= SEARCH_WINDOW_MAX);

    logic past_search_window;
    assign past_search_window = (packet_delta > SEARCH_WINDOW_MAX);

    logic [CNT_WIDTH-1:0] lts0_end_r, lts1_end_r;

    localparam unsigned LTS_SPILLOVER = 4;
    localparam unsigned LTS_MIN_DELTA = 63;
    localparam unsigned LTS_MAX_DELTA = 65;

    logic [CNT_WIDTH-1:0] lts_delta;
    assign lts_delta = (sample_cnt_r - lts0_end_r);

    logic likely_lts1, likely_lts0, likely_no_ltf;
    assign likely_lts0   = ccf_above_i && (lts_delta >= LTS_SPILLOVER) && (lts_delta < LTS_MIN_DELTA);
    assign likely_lts1   = ccf_above_i && (lts_delta >= LTS_MIN_DELTA) && (lts_delta <= LTS_MAX_DELTA);
    assign likely_no_ltf = (lts_delta > LTS_MAX_DELTA);


// Main FSM
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            lts_st_r     <= IDLE;
            packet_idx_r <= CNT_WIDTH'(0);
            lts0_end_r   <= CNT_WIDTH'(0);
            lts1_end_r   <= CNT_WIDTH'(0);
            lts_miss_r   <= 1'd0;
            lts_found_r  <= 1'd0;
        end else begin
            case(lts_st_r)

            (IDLE): begin
                // wait for stf_det high, then note the sample_cnt at this time, also clear status flags
                lts_miss_r  <= 1'd0;
                lts_found_r <= 1'd0;
                if (stf_det_i) begin
                    lts_st_r     <= SEARCH_LTS0;
                    packet_idx_r <= sample_cnt_r;
                end
            end

            (SEARCH_LTS0): begin
                // look for the end of LTS0 300 samples after packet is found
                if (within_search_window & ccf_above_i) begin
                    lts0_end_r <= sample_cnt_r;
                    lts_st_r   <= SEARCH_LTS1;
                end else if (past_search_window) begin
                    lts_miss_r <= 1'd1;
                    lts_st_r   <= IDLE;
                end
            end

            (SEARCH_LTS1): begin
                if (likely_lts1) begin
                    lts1_end_r  <= sample_cnt_r;
                    lts_found_r <= 1'd1;
                    lts_st_r    <= IDLE;
                end else if (likely_lts0) begin
                    // if it shows up here, this is a better LTS0 point
                    // thus we restart search with this sample as the new lts0_end_r
                    lts0_end_r <= sample_cnt_r;
                end else if (likely_no_ltf) begin
                    // if we dont find a partner, we go back to looking for LTS0
                    // SEARCH_LTS0 will signal a miss
                    lts_st_r <= SEARCH_LTS0;
                end
            end

            default: lts_st_r <= IDLE;

            endcase
        end
    end

    assign ltf_miss_o  = lts_miss_r;
    assign ltf_found_o = lts_found_r;
    assign lts0_end_o  = lts0_end_r;
    assign lts1_end_o  = lts1_end_r;

endmodule : ltf_samp

`default_nettype wire
