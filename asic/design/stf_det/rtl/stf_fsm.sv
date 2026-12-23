`timescale 1ns/1ps
`default_nettype none

module stf_fsm #(
    parameter int NUM_STF_HIGH    = 100,  // consecutive samples stf_proposed must stay high before STF_FOUND
    parameter int NUM_STF_TIMEOUT = 100,  // samples to stay in STF_TIMEOUT after the LTF is found (floor frozen, no re-trigger)
    parameter int NUM_LTF_WAIT    = 512   // watchdog: max samples in LTF_WAIT if the LTF stage never answers
) (
    input wire clk_i,
    input wire rstn_i,

    input wire IQ_valid_i,
    input wire stf_proposed_i,

    // LTF stage handshake (1-cycle pulses, only acted on in LTF_WAIT)
    input wire ltf_found_i,   // LTS0/LTS1 pair found: real packet, hold off for NUM_STF_TIMEOUT
    input wire ltf_miss_i,    // no LTF after FOUND: false alarm, re-arm immediately

    // FSM Outputs
    output wire stf_det_o,
    output wire floor_stop_o

);
    logic stf_proposed_d1r, stf_proposed_rising;
    always_ff @(posedge clk_i, negedge rstn_i) begin
        if (~rstn_i) begin
            stf_proposed_d1r <= 1'b0;
        end else begin
            stf_proposed_d1r <= stf_proposed_i;
        end
    end
    assign stf_proposed_rising = (stf_proposed_i & ~stf_proposed_d1r);

    typedef enum logic [2:0] {
        IDLE,        // 3'd0
        STF_HOLD,    // 3'd1
        STF_FOUND,   // 3'd2
        STF_TIMEOUT, // 3'd3
        LTF_WAIT     // 3'd4
    } e_stf_fsm_st;
    e_stf_fsm_st stf_st_r;

    localparam int MAX_CNT       = (NUM_STF_HIGH > NUM_STF_TIMEOUT)
                                 ? ((NUM_STF_HIGH > NUM_LTF_WAIT) ? NUM_STF_HIGH : NUM_LTF_WAIT)
                                 : ((NUM_STF_TIMEOUT > NUM_LTF_WAIT) ? NUM_STF_TIMEOUT : NUM_LTF_WAIT);
    localparam int STF_CNT_WIDTH = $clog2(MAX_CNT);
    logic [STF_CNT_WIDTH-1:0] stf_cnt_r;

    always_ff @(posedge clk_i, negedge rstn_i) begin
    	if (~rstn_i) begin
    	    stf_st_r  <= IDLE;
            stf_cnt_r <= STF_CNT_WIDTH'(0);
    	end else begin
    	    case (stf_st_r)

    			(IDLE): begin
    			    // wait for posedge on stf_det_i
                    // EMA Energy/Noise floor only active in this state.
                    stf_st_r <= (stf_proposed_rising) ? STF_HOLD : IDLE;
    			end

                (STF_HOLD): begin
                    // wait for NUM_STF_HIGH consecutive stf-det assertions per sample
                    if (IQ_valid_i & stf_proposed_i) begin
                        if (stf_cnt_r == NUM_STF_HIGH - STF_CNT_WIDTH'(1)) begin
                            // stf-cnt is reached
                            stf_cnt_r <= STF_CNT_WIDTH'(0);
                            stf_st_r  <= STF_FOUND;
                        end else begin
                            // if count not reached, ++
                            stf_cnt_r <= stf_cnt_r + STF_CNT_WIDTH'(1);
                        end
                    end else if (~stf_proposed_i) begin
                        // if stf-proposed drops, go back to idle
                        stf_cnt_r <= STF_CNT_WIDTH'(0);
                        stf_st_r  <= IDLE;
                    end
                end

                (STF_FOUND): begin
                    // this sends out a pulse on stf_det_o (starts cfo_coarse_est and the LTF search)
                    stf_st_r  <= LTF_WAIT;
                    stf_cnt_r <= STF_CNT_WIDTH'(0);
                end

                (LTF_WAIT): begin
                    // floor frozen while the LTF stage decides if this was a real packet
                    if (ltf_found_i) begin
                        stf_cnt_r <= STF_CNT_WIDTH'(0);
                        stf_st_r  <= STF_TIMEOUT;
                    end else if (ltf_miss_i) begin
                        // false alarm: no LTF, re-arm straight away
                        stf_cnt_r <= STF_CNT_WIDTH'(0);
                        stf_st_r  <= IDLE;
                    end else if (IQ_valid_i) begin
                        if (stf_cnt_r == NUM_LTF_WAIT - STF_CNT_WIDTH'(1)) begin
                            // watchdog: LTF stage never answered
                            stf_cnt_r <= STF_CNT_WIDTH'(0);
                            stf_st_r  <= IDLE;
                        end else begin
                            stf_cnt_r <= stf_cnt_r + STF_CNT_WIDTH'(1);
                        end
                    end
                end

                (STF_TIMEOUT): begin
                    // LTF confirmed: wait for NUM_STF_TIMEOUT samples (rest of SIG / first DATA)
                    if (IQ_valid_i) begin
                        if (stf_cnt_r == NUM_STF_TIMEOUT - STF_CNT_WIDTH'(1)) begin
                            // cnt is reached
                            stf_st_r  <= IDLE;
                            stf_cnt_r <= STF_CNT_WIDTH'(0);
                        end else begin
                            stf_cnt_r <= stf_cnt_r + STF_CNT_WIDTH'(1);
                        end
                    end
                end

                default: begin
                    stf_cnt_r <= STF_CNT_WIDTH'(0);
                    stf_st_r  <= IDLE;
                end

    		endcase
    	end
    end

    assign floor_stop_o = (stf_st_r != IDLE);
    assign stf_det_o    = (stf_st_r == STF_FOUND);


endmodule : stf_fsm

`default_nettype wire
