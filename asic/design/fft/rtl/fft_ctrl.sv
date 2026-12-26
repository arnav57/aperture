`timescale 1ns/1ps
`default_nettype none

module fft_ctrl (
    input wire clk_i,
    input wire rstn_i,

    // trigger
    input wire  ltf_averaged_i,

    // to ltf_buf
    output wire [5:0] ltf_rd_addr_o,
    output wire       copying_ltf_o,
    output wire [5:0] copy_wr_addr_o,
    output wire       copy_wr_en_o,

    // to fft_buf
    output wire       fft_wr_en_o,

    // to fft_addr
    output wire [2:0] round_idx_o,
    output wire [4:0] butterfly_idx_o,

    output wire       fft_done_o
);

    typedef enum logic [2:0] {
        IDLE,   // 3'd0
        COPY,   // 3'd1
        READ,   // 3'd2
        RUN,    // 3'd3
        WRITE   // 3'd4
    } e_fft_st;
    e_fft_st fft_st_r;

    localparam int COPY_COUNT_MAX    = 64;
    localparam int FFT_COUNT_MAX     = 191;
    localparam int WAIT_COUNT_MAX    = 3;

    localparam int COPY_COUNT_WIDTH  = $clog2(COPY_COUNT_MAX + 1);
    localparam int FFT_COUNT_WIDTH   = $clog2(FFT_COUNT_MAX + 1);
    localparam int WAIT_COUNT_WIDTH  = $clog2(WAIT_COUNT_MAX + 1);


    logic [COPY_COUNT_WIDTH-1:0]  copy_cnt_r;
    logic [FFT_COUNT_WIDTH-1:0]   fft_cnt_r;
    logic [WAIT_COUNT_WIDTH-1:0]  wait_cnt_r;
    logic                         fft_done_r;

    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            fft_st_r         <= IDLE;
            copy_cnt_r       <= COPY_COUNT_WIDTH'(0);
            fft_cnt_r        <= FFT_COUNT_WIDTH'(0);
            wait_cnt_r       <= WAIT_COUNT_WIDTH'(0);
            fft_done_r       <= 1'b0;
        end else begin
            case(fft_st_r)

                (IDLE): begin
                    fft_done_r <= 1'b0;
                    if (ltf_averaged_i) begin
                        copy_cnt_r <= COPY_COUNT_WIDTH'(0);
                        wait_cnt_r <= WAIT_COUNT_WIDTH'(0);
                        fft_cnt_r  <= FFT_COUNT_WIDTH'(0);
                        fft_st_r   <= COPY;
                    end
                end

                (COPY): begin
                    copy_cnt_r <= copy_cnt_r + COPY_COUNT_WIDTH'(1);
                    if (copy_cnt_r == COPY_COUNT_MAX) begin
                        fft_st_r <= READ;
                    end
                end

                // read from fft_buf to place things into butterfly
                (READ): begin
                    wait_cnt_r <= WAIT_COUNT_WIDTH'(0);
                    fft_st_r   <= RUN;
                end

                // wait for the 4cc latency of butterfly to complete
                (RUN): begin
                    wait_cnt_r <= wait_cnt_r + WAIT_COUNT_WIDTH'(1);
                    if (wait_cnt_r == WAIT_COUNT_MAX) begin
                        fft_st_r <= WRITE;
                    end
                end

                // write back the butterfly's results into fft_buf
                (WRITE): begin
                    if (fft_cnt_r == FFT_COUNT_MAX) begin
                        fft_st_r   <= IDLE;
                        fft_done_r <= 1'b1;
                    end else begin
                        fft_cnt_r <= fft_cnt_r + FFT_COUNT_WIDTH'(1);
                        fft_st_r  <= READ;
                    end
                end

                default: begin
                    fft_st_r <= IDLE;
                end

            endcase
        end
    end

// derive routing based on FSM state above
    logic copying_ltf, copy_wr_en;
    logic [5:0]  ltf_rd_addr, copy_wr_addr;
    assign copying_ltf  = (fft_st_r == COPY);
    assign ltf_rd_addr  = { copy_cnt_r[0], copy_cnt_r[1], copy_cnt_r[2], copy_cnt_r[3], copy_cnt_r[4], copy_cnt_r[5] }; // reverse bit order
    assign copy_wr_addr = copy_cnt_r - COPY_COUNT_WIDTH'(1);
    assign copy_wr_en   = (fft_st_r == COPY) & (copy_cnt_r != COPY_COUNT_WIDTH'(0));

    logic [2:0] round_idx;
    logic [4:0] butterfly_idx;
    assign round_idx     = fft_cnt_r[7:5];
    assign butterfly_idx = fft_cnt_r[4:0];

// Top level assignments
    assign ltf_rd_addr_o    = ltf_rd_addr;
    assign copying_ltf_o    = copying_ltf;
    assign copy_wr_addr_o   = copy_wr_addr;
    assign copy_wr_en_o     = copy_wr_en;

    assign round_idx_o      = round_idx;
    assign butterfly_idx_o  = butterfly_idx;
    assign fft_wr_en_o      = (fft_st_r == WRITE);

    assign fft_done_o       = fft_done_r;

endmodule : fft_ctrl

`default_nettype wire
