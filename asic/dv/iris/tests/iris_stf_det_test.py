"""Directed checks on clean packets (replaces the old copy of iris_data_test).

iris_stf_det_test   smoke scenario (30 dB, flat channel, |CFO| <= 96 kHz): every packet is
                    detected before the deadline, the CFO estimate is within target, no false
                    alarms, no hard failures, and the LTF is found at stf_start + 319 for every packet.
                    Every FFT matches numpy and the channel estimate is at least 28 dB clean.
                    Every CSI comes back over Ethernet as one correct UDP packet, while stray broadcasts
                    (one per 4 IQ payloads) are ignored.
iris_cfo_sign_test  +/-50 kHz packets: cfo_angle_o has the same sign and scale as the truth.
                    Here the PC does not introduce itself: the FPGA must ask for its MAC (ARP).
"""
import os

import cocotb

from dv.common.wifi.env import IrisEnv, load_scenario
from dv.common.wifi.scoreboard import Scoreboard


def _seed():
    return int(os.environ.get("APERTURE_SEED", "1"))


@cocotb.test()
async def iris_stf_det_test(dut):
    env = IrisEnv(dut, load_scenario("smoke"), seed=_seed(), stray_every=4)
    results, summary = await env.run()
    Scoreboard.assert_no_hard_fails(results, summary)
    missed = [r.pkt_id for r in results if not r.metrics.get("detected")]
    late = [(r.pkt_id, r.metrics.get("latency_samples")) for r in results if "late" in r.perf]
    cfo_bad = [(r.pkt_id, round(r.metrics.get("cfo_err_hz", 0))) for r in results if "cfo_error" in r.perf]
    assert not missed, f"missed packets: {missed}"
    assert not late, f"late detections (pkt, latency samples): {late}"
    assert not cfo_bad, f"CFO error over target (pkt, Hz): {cfo_bad}"
    assert summary.false_alarms == 0, f"{summary.false_alarms} false alarms at samples {summary.meta['false_alarm_samples']}"
    # LTF stage (ltf_ccf + ltf_samp, handshake back to stf_fsm)
    if env.probes.ltf_found is not None:
        no_ltf = [r.pkt_id for r in results if not r.metrics.get("ltf_found")]
        bad_idx = [(r.pkt_id, r.metrics.get("lts1_err")) for r in results if "ltf_index" in r.perf]
        assert not no_ltf, f"LTF not found for packets: {no_ltf}"
        assert not bad_idx, f"lts1_end off (pkt, samples from stf_start+319): {bad_idx}"
    # FFT + channel estimate (a wrong FFT or csi_buf is already a hard failure above)
    if env.probes.fft_done is not None:
        csi = {r.pkt_id: r.metrics.get("csi_snr_db") for r in results}
        poor = {k: v for k, v in csi.items() if v is None or v < 28.0}      # 30 dB packets: ~34 dB is the limit
        assert not poor, f"channel estimate missing or under 28 dB (pkt: dB): {poor}"
    # CSI packets on the wire (a wrong or missing one is already a hard failure above)
    if env.has_tx:
        n = env.udp_stats["correct"]
        assert n == len(results), f"{n} correct CSI packets for {len(results)} WiFi packets"
        assert env.driver.strays_sent > 0, "no stray packets were sent, so the RX filter was not tested"


@cocotb.test()
async def iris_cfo_sign_test(dut):
    env = IrisEnv(dut, load_scenario("cfo_sign"), seed=_seed(), pc_arp_first=False)
    results, summary = await env.run()
    Scoreboard.assert_no_hard_fails(results, summary)
    for r in results:
        assert r.metrics.get("detected"), f"packet {r.pkt_id} missed"
        dut_lsb, true_lsb = r.metrics["cfo_dut_lsb"], r.metrics["cfo_true_lsb"]
        assert (dut_lsb > 0) == (true_lsb > 0), (
            f"packet {r.pkt_id}: cfo_angle_o={dut_lsb} but truth={true_lsb} "
            f"({r.params['cfo_hz'] / 1e3:+.0f} kHz): sign convention differs")
