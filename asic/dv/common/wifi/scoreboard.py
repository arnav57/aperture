"""Scoreboard: maps truth into DUT sample space, routes events to packets, runs the checkers."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .checkers import (CfoChecker, Checker, CsiChecker, DerotChecker, EventMatcher, FftChecker, LtfChecker, PacketContext,
                       PacketResult, StfDetChecker, byte_align_check, pair_results)
from .delivery import DeliveryLog
from .events import DutEvent
from .truth import FS


@dataclass
class RunSummary:
    scenario: str
    seed: int
    n_packets: int
    counts: Dict[str, int]
    hard_fail: List[str]                        # stream-level hard failures (e.g. aligner)
    false_alarms: int
    noise_seconds: float
    delivery: Dict[str, Any]
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def fa_per_s(self) -> float:
        return self.false_alarms / self.noise_seconds if self.noise_seconds > 0 else 0.0

    @property
    def passed(self) -> bool:
        return not self.hard_fail and self.counts.get("HARD_FAIL", 0) == 0

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["fa_per_s"] = self.fa_per_s
        d["passed"] = self.passed
        return d


class Scoreboard:
    def __init__(self, checks: Dict[str, Any], checkers: Optional[List[Checker]] = None, ltf: bool = False,
                 fft: bool = False, csi: bool = False):
        """ltf / fft / csi: the DUT has that stage (env sets them when the probes exist)."""
        self.checks = checks
        self.checkers = checkers or ([StfDetChecker(checks), CfoChecker(checks), DerotChecker(checks)]
                                     + ([LtfChecker(checks)] if ltf else [])
                                     + ([FftChecker(checks), CsiChecker(checks, hw=csi)] if ltf and fft else []))

    def finalize(self, stream, log: DeliveryLog, events: List[DutEvent],
                 iq_in: np.ndarray, iq_derot: Optional[np.ndarray] = None,
                 sample_cycles: Optional[np.ndarray] = None,
                 scenario: str = "", seed: int = 0) -> Tuple[List[PacketResult], RunSummary]:
        truths = [log.map_truth(t) for t in stream.truths]
        expected = log.expected_dut_iq(stream.iq)
        stream_fails, bad = byte_align_check(iq_in, expected)

        matcher = EventMatcher(truths, int(self.checks.get("packet_guard_post", 200)))
        per, noise = matcher.assign(events)

        after_ltf = pair_results(events)
        results: List[PacketResult] = []
        for i, (t, p) in enumerate(zip(truths, stream.params)):
            res = PacketResult(pkt_id=t.pkt_id, seed=t.seed, params=p.to_dict(), truth=t.to_dict())
            nxt = truths[i + 1].stf_start if i + 1 < len(truths) else None
            ctx = PacketContext(truth=t, events=per[i], iq_in=iq_in, iq_derot=iq_derot,
                                sample_cycles=sample_cycles, next_stf_start=nxt, after_ltf=after_ltf)
            if bad.size and np.any((bad >= t.start) & (bad < t.end)):
                res.hard_fail.append("iq_mismatch")
            if t.damaged:
                res.perf.append("udp_drop_in_packet")
            for chk in self.checkers:
                chk.check(ctx, res)
            results.append(res)

        # false alarms: rises in noise regions, after the noise-floor settling time
        ignore = int(self.checks.get("fa_ignore_first", 1024))
        regions = [log.map_region(a, b) for a, b in stream.noise_regions]
        noise_samples = sum(max(0, b - max(a, ignore)) for a, b in regions)
        fas = [e for e in noise if e.source == "stf_det" and e.kind == "rise" and e.sample >= ignore]
        raw_fas = [e for e in noise if e.source == "stf_raw" and e.kind == "rise" and e.sample >= ignore]
        has_raw = any(e.source == "stf_raw" for e in events)

        counts: Dict[str, int] = {"PASS": 0, "PERF": 0, "HARD_FAIL": 0}
        for r in results:
            counts[r.status] += 1
        summary = RunSummary(
            scenario=scenario, seed=seed, n_packets=len(results), counts=counts,
            hard_fail=stream_fails, false_alarms=len(fas), noise_seconds=noise_samples / FS,
            delivery={"payloads_sent": log.payloads_sent, "payloads_dropped": log.payloads_dropped,
                      "payloads_with_junk": log.payloads_with_junk,
                      "delivered_samples": log.delivered_samples, "captured_samples": int(len(iq_in))},
            meta={**stream.meta, "false_alarm_samples": [e.sample for e in fas],
                  "raw_false_alarms": len(raw_fas) if has_raw else None,
                  # FSM false alarms the LTF stage confirmed (bad) vs rejected (the handshake working)
                  "ltf_false_alarms": len([e for e in noise if e.source == "ltf_found" and e.sample >= ignore]),
                  "ltf_false_alarm_samples": [e.sample for e in noise if e.source == "ltf_found" and e.sample >= ignore],
                  "ltf_misses_in_noise": len([e for e in noise if e.source == "ltf_miss" and e.sample >= ignore]),
                  "false_alarms_detail": [{"sample": e.sample, "cycle": e.cycle, "debug": e.debug} for e in fas],
                  "early_rises_ignored": [{"sample": e.sample, "cycle": e.cycle, "debug": e.debug}
                                          for e in noise if e.source == "stf_det" and e.kind == "rise"
                                          and e.sample < ignore]},
        )
        return results, summary

    @staticmethod
    def assert_no_hard_fails(results: List[PacketResult], summary: RunSummary) -> None:
        msgs = list(summary.hard_fail)
        for r in results:
            if r.hard_fail:
                msgs.append(f"packet {r.pkt_id} (seed {r.seed}, snr {r.params['snr_db']:.1f} dB, "
                            f"cfo {r.params['cfo_hz'] / 1e3:.1f} kHz, ch {r.params['channel']}): "
                            f"{', '.join(r.hard_fail)}")
        if msgs:
            raise AssertionError(f"{len(msgs)} hard failure(s):\n  " + "\n  ".join(msgs[:30]))
