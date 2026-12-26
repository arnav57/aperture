`timescale 1ns/1ps
`default_nettype none

module fft (
    input wire clk_i,
    input wire rstn_i,

    // Start pulse + read port of ltf_avg (data 1 cc after address)
    input  wire        ltf_averaged_i,
    output wire [5:0]  lts_rd_ptr_o,
    input  wire [31:0] lts_rd_data_i,   // format: { INT16 (I), INT16 (Q) }

    // Done pulse + read port for the CSI block (data 1 cc after address)
    output wire        fft_done_o,
    input  wire [5:0]  bin_rd_addr_i,
    output wire [35:0] bin_rd_data_o    // format: { INT18 (I), INT18 (Q) }
);

    // fft_ctrl
    logic        copying_ltf;
    logic [5:0]  copy_wr_addr;
    logic        copy_wr_en;
    logic        fft_wr_en;
    logic [2:0]  round_idx;
    logic [4:0]  butterfly_idx;
    logic        fft_done;

    // fft_address
    logic [5:0]  a_addr, b_addr;
    logic [4:0]  w_addr;

    // fft_buf
    logic [5:0]  buf_addr0;
    logic        buf_wr0_en;
    logic [35:0] buf_wr0_data;
    logic [35:0] buf_rd0_data, buf_rd1_data;

    // fft_butterfly
    logic signed [17:0] w_re, w_im;
    logic signed [17:0] x_re, x_im, y_re, y_im;

/// Controller
    fft_ctrl I_fft_ctrl (
        .clk_i           ( clk_i          ),
        .rstn_i          ( rstn_i         ),
        .ltf_averaged_i  ( ltf_averaged_i ),
        .ltf_rd_addr_o   ( lts_rd_ptr_o   ),
        .copying_ltf_o   ( copying_ltf    ),
        .copy_wr_addr_o  ( copy_wr_addr   ),
        .copy_wr_en_o    ( copy_wr_en     ),
        .fft_wr_en_o     ( fft_wr_en      ),
        .round_idx_o     ( round_idx      ),
        .butterfly_idx_o ( butterfly_idx  ),
        .fft_done_o      ( fft_done       )
    );

/// maps (round, butterfly) -> (slot of a, slot of b, slot of twiddle)
    fft_address I_fft_address (
        .round_idx_i     ( round_idx     ),
        .butterfly_idx_i ( butterfly_idx ),
        .a_addr_o        ( a_addr        ),
        .b_addr_o        ( b_addr        ),
        .w_addr_o        ( w_addr        )
    );

/// Twiddle ROM: entry k = exp(-j 2 pi k/64) * 16384, i.e. turn back by k/64
    localparam logic signed [15:0] W_RE [0:31] = '{
         16'sd16384,  16'sd16305,  16'sd16069,  16'sd15679,  //  0..3
         16'sd15137,  16'sd14449,  16'sd13623,  16'sd12665,  //  4..7
         16'sd11585,  16'sd10394,  16'sd9102 ,  16'sd7723 ,  //  8..11
         16'sd6270 ,  16'sd4756 ,  16'sd3196 ,  16'sd1606 ,  // 12..15
         16'sd0    , -16'sd1606 , -16'sd3196 , -16'sd4756 ,  // 16..19
        -16'sd6270 , -16'sd7723 , -16'sd9102 , -16'sd10394,  // 20..23
        -16'sd11585, -16'sd12665, -16'sd13623, -16'sd14449,  // 24..27
        -16'sd15137, -16'sd15679, -16'sd16069, -16'sd16305   // 28..31
    };

    localparam logic signed [15:0] W_IM [0:31] = '{
         16'sd0    , -16'sd1606 , -16'sd3196 , -16'sd4756 ,  //  0..3
        -16'sd6270 , -16'sd7723 , -16'sd9102 , -16'sd10394,  //  4..7
        -16'sd11585, -16'sd12665, -16'sd13623, -16'sd14449,  //  8..11
        -16'sd15137, -16'sd15679, -16'sd16069, -16'sd16305,  // 12..15
        -16'sd16384, -16'sd16305, -16'sd16069, -16'sd15679,  // 16..19
        -16'sd15137, -16'sd14449, -16'sd13623, -16'sd12665,  // 20..23
        -16'sd11585, -16'sd10394, -16'sd9102 , -16'sd7723 ,  // 24..27
        -16'sd6270 , -16'sd4756 , -16'sd3196 , -16'sd1606    // 28..31
    };

    // combinational read: w_addr holds still for the whole butterfly
    assign w_re = 18'(W_RE[w_addr]);
    assign w_im = 18'(W_IM[w_addr]);

/// Port 0 is shared: copy -> butterfly a/X -> CSI readout. Port 1 is only ever butterfly b/Y.
    logic busy_r;   // high from the first copy cycle up to and including the done pulse
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i)             busy_r <= 1'b0;
        else if (ltf_averaged_i) busy_r <= 1'b1;
        else if (fft_done)       busy_r <= 1'b0;
    end

    always_comb begin
        if (copying_ltf)               buf_addr0 = copy_wr_addr;
        else if (busy_r && !fft_done)  buf_addr0 = a_addr;
        else                           buf_addr0 = bin_rd_addr_i;
    end

    // 16 -> 18 bit: << 2 on I and on Q
    assign buf_wr0_data = copying_ltf ? { lts_rd_data_i[31:16], 2'b00, lts_rd_data_i[15:0], 2'b00 }
                                      : { x_re, x_im };
    assign buf_wr0_en   = copy_wr_en | fft_wr_en;

/// Working memory
    fft_buf I_fft_buf (
        .clk_i      ( clk_i          ),
        .addr0_i    ( buf_addr0      ),
        .wr0_en_i   ( buf_wr0_en     ),
        .wr0_data_i ( buf_wr0_data   ),
        .rd0_data_o ( buf_rd0_data   ),
        .addr1_i    ( b_addr         ),
        .wr1_en_i   ( fft_wr_en      ),
        .wr1_data_i ( { y_re, y_im } ),
        .rd1_data_o ( buf_rd1_data   )
    );

/// Butterfly: X = (a + bW)/2, Y = (a - bW)/2
    fft_butterfly #(
        .INPUT_WIDTH ( 18 )
    ) I_fft_butterfly (
        .clk_i  ( clk_i               ),
        .rstn_i ( rstn_i              ),
        .A_re_i ( buf_rd0_data[35:18] ),
        .A_im_i ( buf_rd0_data[17:0]  ),
        .B_re_i ( buf_rd1_data[35:18] ),
        .B_im_i ( buf_rd1_data[17:0]  ),
        .W_re_i ( w_re                ),
        .W_im_i ( w_im                ),
        .X_re_o ( x_re                ),
        .X_im_o ( x_im                ),
        .Y_re_o ( y_re                ),
        .Y_im_o ( y_im                )
    );

/// Top Level Assignments
    assign fft_done_o    = fft_done;
    assign bin_rd_data_o = buf_rd0_data;

endmodule : fft

`default_nettype wire
