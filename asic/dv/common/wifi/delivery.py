"""UDP packetisation of a Stream and the record of what actually reached the DUT.

The aligner resets its byte counter on every tlast, so each payload carries whole samples
(payload_bytes must be a multiple of 4). Injected corners:
    drop_prob  a whole payload is not sent -> its samples never reach the DUT
    odd_prob   1-3 junk bytes appended to a payload -> the aligner must discard them on tlast
DeliveryLog maps stream sample indices to DUT sample indices so truth stays aligned after drops.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

from .truth import PacketTruth


@dataclass
class DeliveryLog:
    n_stream: int
    dropped: List[Tuple[int, int]] = field(default_factory=list)   # [start, end) stream samples
    payloads_sent: int = 0
    payloads_dropped: int = 0
    payloads_with_junk: int = 0

    def __post_init__(self):
        self._rebuild()

    def _rebuild(self):
        self.dropped.sort()
        self._starts = [a for a, _ in self.dropped]
        self._cum = np.cumsum([0] + [b - a for a, b in self.dropped]).tolist()

    @property
    def delivered_samples(self) -> int:
        return self.n_stream - self._cum[-1]

    def dropped_before(self, stream_idx: int) -> int:
        """Samples dropped at stream indices < stream_idx."""
        k = bisect.bisect_right(self._starts, stream_idx) - 1
        if k < 0:
            return 0
        a, b = self.dropped[k]
        return self._cum[k] + (min(stream_idx, b) - a)

    def is_dropped(self, stream_idx: int) -> bool:
        k = bisect.bisect_right(self._starts, stream_idx) - 1
        return k >= 0 and stream_idx < self.dropped[k][1]

    def to_dut_index(self, stream_idx: int) -> Optional[int]:
        if self.is_dropped(stream_idx):
            return None
        return stream_idx - self.dropped_before(stream_idx)

    def expected_dut_iq(self, iq: np.ndarray) -> np.ndarray:
        if not self.dropped:
            return iq
        keep = np.ones(iq.shape[0], dtype=bool)
        for a, b in self.dropped:
            keep[a:b] = False
        return iq[keep]

    def map_truth(self, t: PacketTruth) -> PacketTruth:
        """Truth in DUT sample indices; damaged=True if a drop removed samples inside the packet."""
        lo, hi = t.start, t.end + t.channel_span
        damaged = any(a < hi and b > lo for a, b in self.dropped)
        m = t.shifted(-self.dropped_before(t.start))
        m.damaged = damaged
        return m

    def map_region(self, lo: int, hi: int) -> Tuple[int, int]:
        return lo - self.dropped_before(lo), hi - self.dropped_before(hi)


@dataclass
class Payload:
    data: bytes
    first_sample: int
    n_samples: int
    junk_bytes: int = 0


class Packetizer:
    def __init__(self, payload_bytes: int = 1472, drop_prob: float = 0.0, odd_prob: float = 0.0,
                 ifg_bytes: int = 12, seed: int = 0):
        if payload_bytes % 4 or payload_bytes <= 0:
            raise ValueError("payload_bytes must be a positive multiple of 4 (whole I/Q samples)")
        self.payload_bytes = payload_bytes
        self.drop_prob = drop_prob
        self.odd_prob = odd_prob
        self.ifg_bytes = ifg_bytes
        self.rng = np.random.default_rng(np.random.SeedSequence([int(seed), 0xBA77]))

    def split(self, stream) -> Tuple[List[Payload], DeliveryLog]:
        raw = stream.to_bytes()
        spp = self.payload_bytes // 4
        log = DeliveryLog(n_stream=stream.n_samples)
        sent: List[Payload] = []
        for first in range(0, stream.n_samples, spp):
            n = min(spp, stream.n_samples - first)
            chunk = raw[4 * first:4 * (first + n)]
            if self.drop_prob and self.rng.random() < self.drop_prob:
                log.dropped.append((first, first + n))
                log.payloads_dropped += 1
                continue
            junk = 0
            if self.odd_prob and self.rng.random() < self.odd_prob:
                junk = int(self.rng.integers(1, 4))
                chunk += bytes(self.rng.integers(0, 256, junk, dtype=np.uint8))
                log.payloads_with_junk += 1
            sent.append(Payload(chunk, first, n, junk))
            log.payloads_sent += 1
        log._rebuild()
        return sent, log
