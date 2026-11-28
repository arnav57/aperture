"""Ground truth for generated 802.11 packets.

Every packet the DVIP generates carries a PacketTruth. Indices are absolute sample
indices in the generated stream (Scoreboard maps them to DUT sample indices through
the DeliveryLog when UDP payloads were dropped).

The three things the checkers grade against:
    stf_start  first STF sample (first-arriving channel tap)
    stf_len    STF samples that are fully periodic at the receiver (160 minus the
               channel's span, which smears the front of the STF)
    cfo_angle  true phase advance over 16 samples in BAR16, the format cfo_coarse_est
               drives on cfo_angle_o (32768 = 180 deg, wraps like an int16)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

FS = 20e6                  # complex baseband sample rate
STF_LEN = 160              # 10 x 16-sample periods
LTF_GI_LEN = 32
LTF_SYM_LEN = 64
SIG_LEN = 80
SYM_LEN = 80               # 16 CP + 64
ACF_LAG = 16               # Schmidl-Cox lag used by stf_acf
ACF_WIN = 16               # running-sum window of stf_acf
BAR16_FULL = 1 << 16       # 65536 = 360 deg
CFO_WRAP_HZ = FS / (2 * ACF_LAG)   # +/-625 kHz: lag-16 estimate is ambiguous beyond this


def wrap16(v: int) -> int:
    """Wrap an integer to the int16 range, like the RTL's 16-bit angle."""
    return ((int(v) + 32768) % 65536) - 32768


def cfo_to_bar16(cfo_hz: float, fs: float = FS, lag: int = ACF_LAG) -> int:
    """True CFO angle as the DUT should report it.

    acf = sum x[n] * conj(x[n-16])  ->  angle = 2*pi*f*16/fs
    BAR16 = angle / (2*pi) * 65536 = f * 16 / fs * 65536, wrapped to int16.
    """
    return wrap16(round(cfo_hz * lag / fs * BAR16_FULL))


def bar16_to_hz(lsb: float, fs: float = FS, lag: int = ACF_LAG) -> float:
    """BAR16 angle (or angle error) back to Hz of CFO. 1 LSB ~= 19.07 Hz at 20 MSPS."""
    return lsb * fs / (lag * BAR16_FULL)


@dataclass
class Field:
    name: str
    start: int      # absolute stream sample index
    length: int

    @property
    def end(self) -> int:  # exclusive
        return self.start + self.length

    def shifted(self, delta: int) -> "Field":
        return Field(self.name, self.start + delta, self.length)


@dataclass
class StfWindows:
    """Derived timing windows for the STF checks (absolute sample indices)."""
    rise_earliest: int          # stf_det rising before this is suspicious
    rise_deadline: int          # latest rise that keeps the CFO sum on the ACF plateau
    plateau: Tuple[int, int]    # [first, last] sample where the lag-16 ACF is on its plateau
    miss_after: int             # no rise before this (end of LTF symbol 1) = missed packet


@dataclass
class PacketTruth:
    pkt_id: int
    seed: int
    stf_start: int
    stf_len: int
    cfo_hz: float
    snr_db: float
    channel: str
    n_data_symbols: int
    fields: Dict[str, Field] = field(default_factory=dict)
    channel_span: int = 0                 # samples of channel memory beyond the first tap
    taps: Optional[List[Tuple[float, float, float]]] = None   # (delay_ns, re, im)
    H: Optional[List[Tuple[float, float]]] = None             # 52 used subcarriers, (re, im), k=-26..26 w/o 0
    sfo_ppm: float = 0.0
    overlapped: bool = False              # another packet overlaps this one in time
    damaged: bool = False                 # a dropped UDP payload removed samples inside this packet

    # ------------------------------------------------------------------ derived
    @property
    def cfo_angle(self) -> int:
        """True CFO angle in BAR16 (same format and wrap as cfo_angle_o)."""
        return cfo_to_bar16(self.cfo_hz)

    @property
    def beyond_wrap(self) -> bool:
        return abs(self.cfo_hz) >= CFO_WRAP_HZ

    @property
    def start(self) -> int:
        return self.fields["STF"].start

    @property
    def end(self) -> int:  # exclusive, nominal (without channel tail)
        return max(f.end for f in self.fields.values())

    def windows(self, acf_skip: int = 8, acf_sum: int = 64) -> StfWindows:
        stf = self.fields["STF"]
        plateau_first = stf.start + self.channel_span + ACF_LAG + ACF_WIN - 1   # 31 for a flat channel
        plateau_last = stf.end - 1                                              # 159
        return StfWindows(
            rise_earliest=stf.start + ACF_LAG,
            rise_deadline=plateau_last - acf_skip - acf_sum,                    # ~87
            plateau=(plateau_first, plateau_last),
            miss_after=self.fields["LTF1"].end,
        )

    def shifted(self, delta: int) -> "PacketTruth":
        """Copy with every index moved by delta (used to map stream -> DUT indices)."""
        t = PacketTruth(**{**self.__dict__})
        t.fields = {k: f.shifted(delta) for k, f in self.fields.items()}
        t.stf_start = self.stf_start + delta
        return t

    def to_dict(self, with_channel: bool = False) -> dict:
        d = {
            "pkt_id": self.pkt_id, "seed": self.seed,
            "stf_start": self.stf_start, "stf_len": self.stf_len,
            "cfo_hz": self.cfo_hz, "cfo_angle": self.cfo_angle,
            "snr_db": self.snr_db, "channel": self.channel,
            "n_data_symbols": self.n_data_symbols, "channel_span": self.channel_span,
            "sfo_ppm": self.sfo_ppm, "overlapped": self.overlapped, "damaged": self.damaged,
            "fields": {k: [f.start, f.length] for k, f in self.fields.items()},
        }
        if with_channel:
            d["taps"] = self.taps
            d["H"] = self.H
        return d
