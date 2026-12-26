"""Truth-based checkers. No model of the RTL: every check compares DUT behaviour with the
packet's ground truth (STF start/length, CFO angle) or with the stimulus itself.

Two kinds of outcome per packet:
    hard_fail  functional failures that fail the test at any SNR (sample mismatch,
               chatter, missing or duplicated cfo_valid pulse, ...)
    perf       performance flags (missed, late, CFO error over target, ...) that go to
               the results database and are judged per bin in the regression report
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .events import DutEvent
from .phy import _LTF_SEQ, USED_K
from .truth import FS, PacketTruth, bar16_to_hz, wrap16


@dataclass
class PacketResult:
    pkt_id: int
    seed: int
    params: Dict[str, Any]
    truth: Dict[str, Any]
    metrics: Dict[str, Any] = field(default_factory=dict)
    hard_fail: List[str] = field(default_factory=list)
    perf: List[str] = field(default_factory=list)
    csi: Optional[Dict[str, Any]] = None        # {"est", "true"}: 52 complex each, k = -26..26 w/o 0

    @property
    def status(self) -> str:
        if self.hard_fail:
            return "HARD_FAIL"
        return "PERF" if self.perf else "PASS"

    def to_dict(self) -> dict:
        return {"pkt_id": self.pkt_id, "seed": self.seed, "status": self.status,
                "params": self.params, "truth": self.truth, "metrics": self.metrics,
                "hard_fail": self.hard_fail, "perf": self.perf}


@dataclass
class PacketContext:
    """Everything a checker may look at for one packet (all indices in DUT sample space)."""
    truth: PacketTruth
    events: Dict[str, List[DutEvent]]           # source -> events owned by this packet
    iq_in: Optional[np.ndarray] = None          # aligner output, shape (N, 2)
    iq_derot: Optional[np.ndarray] = None       # derotator output, shape (M, 2)
    sample_cycles: Optional[np.ndarray] = None  # dp_clk cycle of each aligner sample
    next_stf_start: Optional[int] = None
    after_ltf: Optional[Dict[int, List[DutEvent]]] = None   # ltf_found cycle -> fft_done / csi_done it caused

    def of(self, source: str, kind: Optional[str] = None) -> List[DutEvent]:
        evs = self.events.get(source, [])
        return [e for e in evs if kind is None or e.kind == kind]


class Checker(ABC):
    name = "checker"

    def __init__(self, checks: Dict[str, Any]):
        self.checks = checks

    def flag(self, res: PacketResult, truth: PacketTruth, name: str, hard: bool):
        """Hard failures are softened to perf flags when the packet was overlapped or damaged."""
        if hard and not (truth.overlapped or truth.damaged):
            res.hard_fail.append(name)
        else:
            res.perf.append(name)

    @abstractmethod
    def check(self, ctx: PacketContext, res: PacketResult) -> None: ...


class EventMatcher:
    """Assigns each event to the packet whose span contains it (latest start wins), else noise."""

    def __init__(self, truths: List[PacketTruth], guard_post: int):
        self.truths = truths
        self.spans = [(t.stf_start, t.end + t.channel_span + guard_post) for t in truths]

    def owner(self, sample: int) -> Optional[int]:
        best = None
        for i, (a, b) in enumerate(self.spans):
            if a <= sample < b and (best is None or a >= self.spans[best][0]):
                best = i
        return best

    def assign(self, events: List[DutEvent]) -> Tuple[Dict[int, Dict[str, List[DutEvent]]], List[DutEvent]]:
        per: Dict[int, Dict[str, List[DutEvent]]] = {i: {} for i in range(len(self.truths))}
        noise: List[DutEvent] = []
        for e in sorted(events, key=lambda e: (e.sample, e.cycle)):
            k = self.owner(e.sample)
            if k is None:
                noise.append(e)
            else:
                per[k].setdefault(e.source, []).append(e)
        return per, noise


class StfDetChecker(Checker):
    """stf_det must rise inside the STF, early enough for the CFO sum, once per packet."""
    name = "stf_det"

    def check(self, ctx, res):
        t = ctx.truth
        w = t.windows()
        rises = ctx.of("stf_det", "rise")
        falls = ctx.of("stf_det", "fall")
        in_win = [r for r in rises if t.stf_start <= r.sample < w.miss_after]
        body = [r for r in rises if r.sample >= w.miss_after]
        m = res.metrics
        m["rises_in_body"] = len(body)
        if body:
            res.perf.append("rise_in_body")
            m["body_rise_offsets"] = [r.sample - t.stf_start for r in body]
            if body[0].debug:
                m["body_rise_debug"] = body[0].debug
        if not in_win:
            m["detected"] = 0
            res.perf.append("missed")
            return
        r0 = in_win[0]
        m["detected"] = 1
        m["rise_sample"] = r0.sample
        m["latency_samples"] = r0.sample - t.stf_start
        m["latency_us"] = (r0.sample - t.stf_start) / FS * 1e6
        m["deadline_margin"] = w.rise_deadline - r0.sample
        if r0.debug:
            m["rise_debug"] = r0.debug
        # raw proposal (before stf_fsm), for diagnostics: how long it held, how often it toggled
        raw_r = [r for r in ctx.of("stf_raw", "rise") if t.stf_start <= r.sample < w.miss_after]
        if raw_r:
            raw_f = [f for f in ctx.of("stf_raw", "fall") if f.sample >= raw_r[0].sample]
            m["raw_latency_samples"] = raw_r[0].sample - t.stf_start
            m["raw_rises"] = len(raw_r)
            if raw_f:
                m["raw_high_samples"] = raw_f[0].sample - raw_r[0].sample
            if raw_r[0].debug:
                m["raw_rise_debug"] = raw_r[0].debug
        m["raw_rises_in_body"] = len([r for r in ctx.of("stf_raw", "rise") if r.sample >= w.miss_after])
        if ctx.sample_cycles is not None and 0 <= r0.sample < len(ctx.sample_cycles):
            m["proc_latency_cycles"] = int(r0.cycle - ctx.sample_cycles[r0.sample])
        if r0.sample < w.rise_earliest:
            res.perf.append("early")
        if r0.sample > w.rise_deadline:
            res.perf.append("late")
        if len(in_win) > 1:
            m["chatter_rises"] = len(in_win)
            self.flag(res, t, "chatter", hard=bool(self.checks.get("chatter_is_hard", True)))
        f0 = next((f for f in falls if (f.sample, f.cycle) > (r0.sample, r0.cycle) or f.sample > r0.sample), None)
        if f0 is not None:
            m["high_samples"] = f0.sample - r0.sample
            m["fall_after_stf_end"] = f0.sample - (t.stf_start + 160)
            tail_max = self.checks.get("stf_fall_tail_max")
            if tail_max is not None and m["fall_after_stf_end"] > tail_max:
                res.perf.append("held_long")
        else:
            m["high_samples"] = None
            res.perf.append("no_fall")


class CfoChecker(Checker):
    """One cfo_valid pulse per detection; cfo_angle_o compared with the true BAR16 angle."""
    name = "cfo"

    def check(self, ctx, res):
        t = ctx.truth
        m = res.metrics
        m["cfo_true_lsb"] = t.cfo_angle
        pulses = ctx.of("cfo", "pulse")
        rise = m.get("rise_sample")
        if rise is None:
            if pulses:
                res.perf.append("cfo_without_detection")
            return
        win = int(self.checks.get("cfo_pulse_window", 400))
        stop = rise + win if ctx.next_stf_start is None else min(rise + win, ctx.next_stf_start)
        pulses = [p for p in pulses if rise <= p.sample < stop]
        m["cfo_pulses"] = len(pulses)
        if not pulses:
            self.flag(res, t, "no_cfo_pulse", hard=True)
            return
        if len(pulses) > 1:
            self.flag(res, t, "multiple_cfo_pulses", hard=True)
        p = pulses[0]
        err = wrap16(p.value - t.cfo_angle)
        m["cfo_dut_lsb"] = p.value
        m["cfo_err_lsb"] = err
        m["cfo_err_hz"] = bar16_to_hz(err)
        m["cfo_pulse_sample"] = p.sample
        m["cfo_latency_samples"] = p.sample - t.stf_start
        if t.beyond_wrap:
            res.perf.append("cfo_beyond_wrap")
        elif abs(m["cfo_err_hz"]) > float(self.checks.get("cfo_err_hz_max", 15e3)):
            res.perf.append("cfo_error")
        if p.sample >= t.fields["LTF1"].start:
            res.perf.append("cfo_after_ltf1_start")


def _lag64_cfo_hz(y1: np.ndarray, y2: np.ndarray) -> float:
    return float(np.angle(np.sum(y2 * np.conj(y1))) * FS / (2 * np.pi * 64))


def _c(iq: np.ndarray) -> np.ndarray:
    return iq[:, 0].astype(float) + 1j * iq[:, 1].astype(float)


class DerotChecker(Checker):
    """After derotation the LTF should show ~0 Hz residual CFO and unchanged magnitude."""
    name = "derot"

    def check(self, ctx, res):
        t = ctx.truth
        m = res.metrics
        if ctx.iq_derot is None or ctx.iq_in is None:
            return
        p_sample = m.get("cfo_pulse_sample")
        if p_sample is None:
            return
        l1, l2 = t.fields["LTF1"], t.fields["LTF2"]
        if p_sample >= l1.start:
            res.perf.append("derot_skipped_late_cfo")
            return
        if l2.end > min(len(ctx.iq_derot), len(ctx.iq_in)):
            res.perf.append("derot_short_capture")
            return
        d = _c(ctx.iq_derot)
        x = _c(ctx.iq_in)
        m["derot_residual_hz"] = _lag64_cfo_hz(d[l1.start:l1.end], d[l2.start:l2.end])
        if abs(t.cfo_hz) < FS / 128:          # lag-64 estimate is unambiguous below 156 kHz
            m["derot_input_cfo_hz"] = _lag64_cfo_hz(x[l1.start:l1.end], x[l2.start:l2.end])
        rms_in = np.sqrt(np.mean(np.abs(x[l1.start:l2.end]) ** 2))
        rms_out = np.sqrt(np.mean(np.abs(d[l1.start:l2.end]) ** 2))
        m["derot_gain"] = float(rms_out / rms_in) if rms_in > 0 else None
        if abs(m["derot_residual_hz"]) > float(self.checks.get("derot_residual_hz_max", 15e3)):
            res.perf.append("derot_residual")
        tol = float(self.checks.get("derot_gain_tol", 0.1))
        if m["derot_gain"] is not None and abs(m["derot_gain"] - 1) > tol:
            res.perf.append("derot_gain")


LTS1_END_OFFSET = 319     # last sample of LTS1 (LTF symbol 2) relative to stf_start: 160 + 32 + 64 + 63


def unwrap16(idx16: int, near: int) -> int:
    """16-bit sample index from the RTL -> the full index closest to `near` (the event's sample)."""
    return near + ((int(idx16) - near + 32768) % 65536) - 32768


class LtfChecker(Checker):
    """After each stf_det, ltf_samp must answer exactly once (ltf_found or ltf_miss). On a found,
    lts1_end must sit at the end of LTS1 (stf_start + 319, later by up to the channel span) and
    lts0_end 64 (+/-1) samples before it."""
    name = "ltf"

    def check(self, ctx, res):
        t = ctx.truth
        m = res.metrics
        found = ctx.of("ltf_found", "pulse")
        miss = ctx.of("ltf_miss", "pulse")
        rise = m.get("rise_sample")
        if rise is None:
            if found:
                res.perf.append("ltf_without_detection")
            return
        win = int(self.checks.get("ltf_result_window", 400))
        stop = rise + win if ctx.next_stf_start is None else min(rise + win, ctx.next_stf_start)
        found = [e for e in found if rise <= e.sample < stop]
        miss = [e for e in miss if rise <= e.sample < stop]
        m["ltf_found"] = int(bool(found))
        m["ltf_found_pulses"] = len(found)
        m["ltf_miss_pulses"] = len(miss)
        if found and miss:
            self.flag(res, t, "ltf_found_and_miss", hard=True)
        if len(found) > 1:
            self.flag(res, t, "multiple_ltf_found", hard=True)
        if len(miss) > 1:
            self.flag(res, t, "multiple_ltf_miss", hard=True)
        if not found and not miss:
            self.flag(res, t, "no_ltf_result", hard=True)
            return
        if not found:
            res.perf.append("ltf_miss")
            m["ltf_miss_sample"] = miss[0].sample
            m["ltf_miss_after_rise"] = miss[0].sample - rise
            return
        f = found[0]
        if f.value is None:
            return
        lts1 = unwrap16(f.value, f.sample)
        expected = t.stf_start + LTS1_END_OFFSET
        m["lts1_end"] = lts1
        m["lts1_expected"] = expected
        m["lts1_err"] = lts1 - expected
        m["ltf_found_sample"] = f.sample
        m["ltf_found_after_lts1"] = f.sample - lts1        # processing latency in samples
        lo = -int(self.checks.get("lts1_early_tol", 1))
        hi = int(self.checks.get("lts1_late_tol", 2)) + int(t.channel_span)
        if not lo <= m["lts1_err"] <= hi:
            res.perf.append("ltf_index")
        if f.debug and f.debug.get("lts0_end") is not None:
            lts0 = unwrap16(f.debug["lts0_end"], f.sample)
            m["lts0_end"] = lts0
            m["lts_gap"] = lts1 - lts0
            if not 63 <= m["lts_gap"] <= 65:
                self.flag(res, t, "lts_gap", hard=True)     # ltf_samp only pairs peaks 63..65 apart


def pair_results(events: List[DutEvent]) -> Dict[int, List[DutEvent]]:
    """Each fft_done / csi_done belongs to the last ltf_found before it (they land 180-300 samples later,
    which can already be inside the next packet)."""
    out: Dict[int, List[DutEvent]] = {}
    current: Optional[int] = None
    for e in sorted((e for e in events if e.source in ("ltf_found", "fft_done", "csi_done")), key=lambda e: e.cycle):
        if e.source == "ltf_found":
            current = e.cycle
            out[current] = []
        elif current is not None:
            out[current].append(e)
    return out


class FftChecker(Checker):
    """After every ltf_found: one fft_done, and 64 bins equal to numpy's FFT of the averaged LTS taken
    from the derotator output (functional, any SNR -> hard)."""
    name = "fft"

    def check(self, ctx, res):
        t, m = ctx.truth, res.metrics
        if not m.get("ltf_found") or m.get("lts1_end") is None:
            return
        rise = m["rise_sample"]
        found = next(e for e in ctx.of("ltf_found", "pulse") if e.sample >= rise)
        done = [e for e in (ctx.after_ltf or {}).get(found.cycle, []) if e.source == "fft_done"]
        m["fft_done_pulses"] = len(done)
        if len(done) != 1:
            self.flag(res, t, "no_fft_done" if not done else "multiple_fft_done", hard=True)
            return
        m["fft_latency_cycles"] = done[0].cycle - found.cycle
        m["fft_done_sample"] = done[0].sample
        bins = (done[0].debug or {}).get("bins")
        if bins is None:
            res.hard_fail.append("fft_unknown_bits")
            return

        a = m["lts1_end"] - 127 - int(self.checks.get("lts_pushback", 5))
        if ctx.iq_derot is None or a < 0 or a + 128 > len(ctx.iq_derot):
            return
        w = ctx.iq_derot[a:a + 128].astype(np.int64)
        avg = (w[:64] + w[64:]) >> 1
        exp = np.fft.fft(avg[:, 0] + 1j * avg[:, 1]) / 16
        err = np.abs(bins - exp)
        m["fft_err_max_lsb"] = float(err.max())
        if err.max() > 6 + 2e-4 * np.abs(exp).max():
            m["fft_bad_bins"] = int(np.sum(err > 6 + 2e-4 * np.abs(exp).max()))
            res.hard_fail.append("fft_mismatch")


class CsiChecker(Checker):
    """After every fft_done: one csi_done, and csi_buf slot n equal to bin[k] * L[k] exactly, for
    k = -26..-1, +1..+26 (moving and negating integers has no rounding -> hard). Then those slots are
    compared with the channel the generator applied (depends on SNR -> metric + perf flag).

    csi_snr_db      power of the true channel / power of the estimate's error, over the 52 subcarriers
    csi_limit_db    the same for a perfect receiver: only the packet's noise, averaged over two LTS
                    (snr_db + 3.9 dB). Luck of the noise moves single packets by 1-2 dB either way.
    One common complex gain is fitted out (level and phase are arbitrary) and the known window position
    is taken out (it is only a phase slope across subcarriers).

    hw=False: the DUT has no csi stage, so the slots are worked out here from the FFT bins.
    """
    name = "csi"

    def __init__(self, checks: Dict[str, Any], hw: bool = True):
        super().__init__(checks)
        self.hw = hw

    def check(self, ctx, res):
        t, m = ctx.truth, res.metrics
        if m.get("fft_done_pulses") != 1 or any(f.startswith("fft_") for f in res.hard_fail):
            return
        found = next(e for e in ctx.of("ltf_found", "pulse") if e.sample >= m["rise_sample"])
        after = (ctx.after_ltf or {}).get(found.cycle, [])
        fft = next(e for e in after if e.source == "fft_done")
        k = USED_K
        slots = fft.debug["bins"][k % 64] * _LTF_SEQ[k + 26].real
        if self.hw:
            done = [e for e in after if e.source == "csi_done"]
            m["csi_done_pulses"] = len(done)
            if len(done) != 1:
                self.flag(res, t, "no_csi_done" if not done else "multiple_csi_done", hard=True)
                return
            m["csi_latency_cycles"] = done[0].cycle - found.cycle
            got = (done[0].debug or {}).get("slots")
            if got is None:
                res.hard_fail.append("csi_unknown_bits")
                return
            wrong = np.flatnonzero(got != slots)
            if wrong.size:
                m["csi_wrong_slots"] = wrong.tolist()
                res.hard_fail.append("csi_mismatch")
                return
            slots = got

        if t.H is None or m.get("lts1_end") is None:
            return
        a = m["lts1_end"] - 127 - int(self.checks.get("lts_pushback", 5))
        shift = a - (t.stf_start + 192)                    # window start relative to the true LTS0 start
        est = slots * np.exp(-2j * np.pi * k * shift / 64)
        true = np.array([complex(*h) for h in t.H])
        p_true = float(np.sum(np.abs(true) ** 2))
        g = np.sum(np.conj(true) * est) / p_true
        e = est / g - true if g != 0 else np.full(est.shape, np.inf)
        m["csi_snr_db"] = float(10 * np.log10(p_true / max(float(np.sum(np.abs(e) ** 2)), 1e-12)))
        m["csi_limit_db"] = float(t.snr_db + 10 * np.log10(2 * 64 / 52))   # snr_db is after the channel
        res.csi = {"est": est / g if g != 0 else est, "true": true}
        if m["csi_snr_db"] < m["csi_limit_db"] - float(self.checks.get("csi_margin_db", 4.0)):
            res.perf.append("csi_quality")


def byte_align_check(iq_in: np.ndarray, expected: np.ndarray) -> Tuple[List[str], np.ndarray]:
    """Aligner output must equal the delivered stimulus sample-for-sample.
    Returns (stream-level hard failures, indices of mismatching samples)."""
    fails: List[str] = []
    n = min(len(iq_in), len(expected))
    bad = np.flatnonzero((iq_in[:n] != expected[:n]).any(axis=1)) if n else np.zeros(0, dtype=int)
    if len(iq_in) != len(expected):
        fails.append(f"sample_count: got {len(iq_in)}, expected {len(expected)}")
    if bad.size:
        fails.append(f"iq_mismatch: {bad.size} samples, first at {int(bad[0])} "
                     f"(got {iq_in[bad[0]].tolist()}, expected {expected[bad[0]].tolist()})")
    return fails, bad
