"""Functional coverage over the drawn packet knobs.

Bins are fixed so runs can be merged; only bins that intersect the scenario's ranges
count as expected (holes are reported against those).
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Dict, Iterable, List, Optional

SNR_EDGES = list(range(-10, 45, 5))                      # 5 dB bins
CFO_EDGES = list(range(-700_000, 700_001, 50_000))       # 50 kHz bins
NOISE_EDGES = list(range(-80, -9, 5))                    # dBFS
GAP_BINS = [("overlap", -10**9, 0), ("short", 0, 500), ("medium", 500, 2000), ("long", 2000, 10**9)]


def _bin(v: float, edges: List[float]) -> Optional[str]:
    for lo, hi in zip(edges, edges[1:]):
        if lo <= v < hi:
            return f"[{lo:g},{hi:g})"
    return None


def _bins_in(lo: float, hi: float, edges: List[float]) -> List[str]:
    out = []
    for a, b in zip(edges, edges[1:]):
        if (a <= hi and b > lo) or (lo == hi and a <= lo < b):
            out.append(f"[{a:g},{b:g})")
    return out


class CoverageModel:
    def __init__(self, cfg=None):
        self.hits: Dict[str, Counter] = {k: Counter() for k in ("snr_db", "cfo_hz", "channel", "noise_dbfs", "gap", "corner")}
        self.expected: Dict[str, set] = {k: set() for k in self.hits}
        if cfg is not None:
            self._expect(cfg)

    def _expect(self, cfg):
        def rng(r):
            vals = r.values if r.values is not None else [r.lo, r.hi]
            return min(vals), max(vals)

        def exp(r, edges):
            if r.values is not None:      # discrete values / grid axis: only their bins
                return {b for b in (_bin(v, edges) for v in r.values) if b}
            return set(_bins_in(*rng(r), edges))
        if cfg.packets == 0:
            return
        self.expected["snr_db"] = exp(cfg.snr_db, SNR_EDGES)
        self.expected["cfo_hz"] = exp(cfg.cfo_hz, CFO_EDGES)
        self.expected["channel"] = set(cfg.channels)
        self.expected["noise_dbfs"] = exp(cfg.noise_dbfs, NOISE_EDGES)
        glo, ghi = rng(cfg.gap_samples)
        self.expected["gap"] = {n for n, a, b in GAP_BINS if a <= ghi and b > glo}

    def sample(self, params: Iterable, noise_dbfs: Optional[float] = None, log=None, truths=None):
        for p in params:
            self.hits["snr_db"][_bin(p.snr_db, SNR_EDGES)] += 1
            self.hits["cfo_hz"][_bin(p.cfo_hz, CFO_EDGES)] += 1
            self.hits["channel"][p.channel] += 1
            g = next(n for n, a, b in GAP_BINS if a <= p.gap_before < b)
            self.hits["gap"][g] += 1
            if abs(abs(p.cfo_hz) - 625e3) < 50e3:
                self.hits["corner"]["cfo_near_wrap"] += 1
            if noise_dbfs is not None:
                self.hits["noise_dbfs"][_bin(noise_dbfs, NOISE_EDGES)] += 1
        if log is not None:
            if log.payloads_dropped:
                self.hits["corner"]["udp_drop"] += log.payloads_dropped
            if log.payloads_with_junk:
                self.hits["corner"]["odd_payload"] += log.payloads_with_junk
        if truths is not None:
            self.hits["corner"]["overlap"] += sum(1 for t in truths if t.overlapped)

    def holes(self, min_hits: int = 1) -> Dict[str, List[str]]:
        return {k: sorted(b for b in exp if self.hits[k][b] < min_hits)
                for k, exp in self.expected.items() if exp}

    def to_dict(self) -> dict:
        return {"hits": {k: dict(v) for k, v in self.hits.items()},
                "expected": {k: sorted(v) for k, v in self.expected.items()}}
