"""Checker / scoreboard logic, exercised with hand-built DUT events (no simulator)."""
import numpy as np
import pytest

from dv.common.wifi.coverage import CoverageModel
from dv.common.wifi.delivery import DeliveryLog, Packetizer
from dv.common.wifi.events import DutEvent
from dv.common.wifi.results import ResultWriter
from dv.common.wifi.scenario import Range, Scenario, ScenarioConfig
from dv.common.wifi.scoreboard import Scoreboard
from dv.common.wifi.truth import FS


def make_stream(**kw):
    cfg = ScenarioConfig(**{"packets": 3, "snr_db": Range(25, 25), "cfo_hz": Range(-80e3, 80e3),
                            "gap_samples": Range(1000, 1000), **kw})
    return cfg, Scenario(cfg, 5).build()


def good_events(stream, rise_at=60, fall_at=175, pulse_at=150):
    ev = []
    for t in stream.truths:
        s = t.stf_start
        ev += [DutEvent("stf_det", "rise", s + rise_at, 10 * (s + rise_at)),
               DutEvent("stf_det", "fall", s + fall_at, 10 * (s + fall_at)),
               DutEvent("cfo", "pulse", s + pulse_at, 10 * (s + pulse_at), t.cfo_angle)]
    return ev


def run(cfg, stream, events, iq_in=None, iq_derot=None, log=None):
    log = log or DeliveryLog(stream.n_samples)
    iq_in = log.expected_dut_iq(stream.iq) if iq_in is None else iq_in
    return Scoreboard(cfg.checks).finalize(stream, log, events, iq_in, iq_derot,
                                           sample_cycles=np.arange(len(iq_in)) * 10)


# ------------------------------------------------------------------ delivery
def test_packetizer_payloads_are_whole_samples_and_drops_are_logged():
    cfg, s = make_stream()
    pk = Packetizer(payload_bytes=1472, drop_prob=0.3, odd_prob=0.5, seed=1)
    payloads, log = pk.split(s)
    assert all((len(p.data) - p.junk_bytes) % 4 == 0 for p in payloads)
    assert log.payloads_dropped > 0 and log.payloads_with_junk > 0
    assert log.delivered_samples == sum(p.n_samples for p in payloads)
    exp = log.expected_dut_iq(s.iq)
    joined = np.concatenate([s.iq[p.first_sample:p.first_sample + p.n_samples] for p in payloads])
    assert np.array_equal(exp, joined)


def test_delivery_index_mapping():
    log = DeliveryLog(1000, dropped=[(100, 200), (500, 550)])
    assert log.to_dut_index(50) == 50
    assert log.to_dut_index(150) is None
    assert log.to_dut_index(300) == 200
    assert log.to_dut_index(600) == 450
    assert log.delivered_samples == 850
    assert log.map_region(0, 1000) == (0, 850)


def test_map_truth_marks_damage():
    cfg, s = make_stream()
    t = s.truths[1]
    log = DeliveryLog(s.n_samples, dropped=[(t.start + 10, t.start + 20)])
    m = log.map_truth(t)
    assert m.damaged and m.stf_start == t.stf_start
    later = log.map_truth(s.truths[2])
    assert later.stf_start == s.truths[2].stf_start - 10 and not later.damaged


# ------------------------------------------------------------------ checkers
def test_ideal_behaviour_passes():
    cfg, s = make_stream()
    results, summary = run(cfg, s, good_events(s))
    assert [r.status for r in results] == ["PASS"] * 3, [r.perf + r.hard_fail for r in results]
    r = results[0]
    assert r.metrics["latency_samples"] == 60
    assert r.metrics["cfo_err_lsb"] == 0
    assert r.metrics["fall_after_stf_end"] == 15
    assert r.metrics["proc_latency_cycles"] == 0
    assert summary.passed and summary.false_alarms == 0
    Scoreboard.assert_no_hard_fails(results, summary)


def test_missed_late_and_chatter():
    cfg, s = make_stream()
    ev = good_events(s)
    t0, t1, t2 = s.truths
    ev = [e for e in ev if not (e.source == "stf_det" and t0.start <= e.sample < t0.end)]   # miss pkt 0
    ev = [e for e in ev if not (e.source == "cfo" and t0.start <= e.sample < t0.end)]
    ev = [e if not (e.source == "stf_det" and e.kind == "rise" and t1.start <= e.sample < t1.end)
          else DutEvent("stf_det", "rise", t1.stf_start + 120, 0) for e in ev]               # late pkt 1
    ev.append(DutEvent("stf_det", "rise", t2.stf_start + 90, 1))                              # chatter pkt 2
    results, summary = run(cfg, s, ev)
    assert "missed" in results[0].perf
    assert "late" in results[1].perf
    assert "chatter" in results[2].hard_fail
    with pytest.raises(AssertionError):
        Scoreboard.assert_no_hard_fails(results, summary)


def test_cfo_error_and_pulse_count():
    cfg, s = make_stream()
    ev = good_events(s)
    t0, t1, _ = s.truths
    ev = [DutEvent(e.source, e.kind, e.sample, e.cycle, e.value + 2000)
          if e.source == "cfo" and t0.start <= e.sample < t0.end else e for e in ev]
    ev = [e for e in ev if not (e.source == "cfo" and t1.start <= e.sample < t1.end)]
    results, _ = run(cfg, s, ev)
    assert "cfo_error" in results[0].perf
    assert results[0].metrics["cfo_err_hz"] == pytest.approx(2000 * FS / (16 * 65536))
    assert "no_cfo_pulse" in results[1].hard_fail


def test_false_alarm_counted_only_in_noise_after_settling():
    cfg, s = make_stream()
    lo, hi = s.noise_regions[1]
    ev = good_events(s) + [DutEvent("stf_det", "rise", lo + 10, 0), DutEvent("stf_det", "rise", 100, 0)]
    _, summary = run(cfg, s, ev)
    assert summary.false_alarms == 1
    assert summary.noise_seconds > 0


def test_aligner_mismatch_is_hard():
    cfg, s = make_stream()
    iq = s.iq.copy()
    t = s.truths[0]
    iq[t.start + 5] = iq[t.start + 5][::-1]
    results, summary = run(cfg, s, good_events(s), iq_in=iq)
    assert any("iq_mismatch" in m for m in summary.hard_fail)
    assert "iq_mismatch" in results[0].hard_fail


def test_derot_residual_near_zero_for_ideal_correction():
    cfg, s = make_stream()
    x = s.complex()
    d = x.copy()
    for t in s.truths:   # an ideal derotator: remove each packet's CFO from the LTF onwards
        n = np.arange(t.fields["LTF_GI"].start, t.end)
        d[n] = x[n] * np.exp(-2j * np.pi * t.cfo_hz * n / FS)
    derot = np.stack([d.real, d.imag], axis=1)
    results, _ = run(cfg, s, good_events(s), iq_derot=derot)
    for r, t in zip(results, s.truths):
        assert abs(r.metrics["derot_residual_hz"]) < 2e3
        assert r.metrics["derot_input_cfo_hz"] == pytest.approx(t.cfo_hz, abs=3e3)
        assert r.metrics["derot_gain"] == pytest.approx(1.0, abs=0.01)


def test_overlap_softens_hard_fails():
    cfg = ScenarioConfig(packets=2, gap_samples=Range(-300, -300), snr_db=Range(25, 25))
    s = Scenario(cfg, 2).build()
    ev = good_events(s)
    ev = [e for e in ev if e.source != "cfo"]
    results, _ = run(cfg, s, ev)
    assert all("no_cfo_pulse" in r.perf and not r.hard_fail for r in results)


# ------------------------------------------------------------------ coverage + results
def test_coverage_and_results(tmp_path):
    cfg, s = make_stream()
    cov = CoverageModel(cfg)
    cov.sample(s.params, noise_dbfs=s.meta["noise_dbfs"], truths=s.truths)
    assert cov.hits["channel"]["A"] == 3
    assert "[-100000,-50000)" in cov.expected["cfo_hz"]
    results, summary = run(cfg, s, good_events(s))
    w = ResultWriter(tmp_path, cfg.name, 5, replay_cmd="python run.py ...")
    w.write(results, summary, cov)
    lines = (tmp_path / "results.jsonl").read_text().splitlines()
    assert len(lines) == 3
    d = w.dump_failure(results[0], s)
    assert (d / "samples.bin").stat().st_size > 0 and (d / "replay.txt").exists()


def test_debug_snapshot_reaches_metrics_and_false_alarm_detail():
    cfg, s = make_stream()
    ev = good_events(s)
    for e in ev:
        if e.source == "stf_det" and e.kind == "rise":
            e.debug = {"acf_abs_sq": 9, "threshold_r": 3}
    lo, _ = s.noise_regions[1]
    ev.append(DutEvent("stf_det", "rise", lo + 10, 0, debug={"acf_abs_sq": 2, "threshold_r": 1}))
    ev.append(DutEvent("stf_det", "rise", 100, 0, debug={"acf_abs_sq": 2, "threshold_r": 0}))
    results, summary = run(cfg, s, ev)
    assert results[0].metrics["rise_debug"]["acf_abs_sq"] == 9
    assert summary.meta["false_alarms_detail"][0]["debug"]["threshold_r"] == 1
    assert summary.meta["early_rises_ignored"][0]["sample"] == 100


def test_raw_proposal_metrics_and_fsm_level_false_alarms():
    cfg, s = make_stream()
    ev = good_events(s)
    t = s.truths[0]
    ev += [DutEvent("stf_raw", "rise", t.stf_start + 30, 0), DutEvent("stf_raw", "fall", t.stf_start + 158, 0),
           DutEvent("stf_raw", "rise", t.stf_start + 400, 0)]                      # raw blip in the body
    lo, _ = s.noise_regions[1]
    ev += [DutEvent("stf_raw", "rise", lo + 50, 0)]                               # raw proposal in noise
    results, summary = run(cfg, s, ev)
    m = results[0].metrics
    assert m["raw_latency_samples"] == 30 and m["raw_high_samples"] == 128 and m["raw_rises_in_body"] == 1
    assert results[0].status == "PASS"           # raw blips are diagnostics, not failures
    assert summary.false_alarms == 0 and summary.meta["raw_false_alarms"] == 1
