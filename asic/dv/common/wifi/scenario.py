"""Scenario configuration and stream building.

A ScenarioConfig (usually loaded from YAML) fixes some knobs and randomises the rest.
Scenario(cfg, seed) turns it into a Stream: int16 I/Q samples plus one PacketTruth per
packet. Everything is reproducible from (cfg, seed); each packet has its own seed derived
from (stream seed, packet index).

YAML values for a Range:
    5               fixed value
    [lo, hi]        uniform in [lo, hi]
    {values: [...]} random choice from the list (also the grid axis when grid: true)
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

import numpy as np

from .channel import (CARRIER_HZ, Awgn, Cfo, DcOffset, GainQuantize, IqImbalance, Multipath,
                      NoiseBurst, PhaseNoise, Sfo, StreamStage, ToneInterferer)
from .phy import NonHtTx
from .truth import Field, PacketTruth

FULL_SCALE = 32767.0


# --------------------------------------------------------------------------- config
@dataclass
class Range:
    lo: float = 0.0
    hi: float = 0.0
    values: Optional[List[Any]] = None

    @classmethod
    def parse(cls, v: Union[int, float, list, dict, "Range", None], default: float = 0.0) -> "Range":
        if v is None:
            return cls(default, default)
        if isinstance(v, Range):
            return v
        if isinstance(v, (int, float)):
            return cls(float(v), float(v))
        if isinstance(v, (list, tuple)):
            if len(v) != 2:
                raise ValueError(f"range must be [lo, hi], got {v}")
            return cls(float(v[0]), float(v[1]))
        if isinstance(v, dict) and "values" in v:
            return cls(values=list(v["values"]))
        raise ValueError(f"cannot parse range from {v!r}")

    def draw(self, rng: np.random.Generator) -> float:
        if self.values is not None:
            return self.values[int(rng.integers(len(self.values)))]
        return float(self.lo if self.lo == self.hi else rng.uniform(self.lo, self.hi))

    def draw_int(self, rng: np.random.Generator) -> int:
        if self.values is not None:
            return int(self.draw(rng))
        return int(rng.integers(int(self.lo), int(self.hi) + 1))

    def axis(self) -> List[Any]:
        if self.values is not None:
            return list(self.values)
        return [self.lo] if self.lo == self.hi else [self.lo, self.hi]

    def to_yaml(self):
        if self.values is not None:
            return {"values": self.values}
        return self.lo if self.lo == self.hi else [self.lo, self.hi]


DEFAULT_CHECKS = {
    "cfo_err_hz_max": 15e3,        # |CFO error| allowed before a packet is flagged (open question in the plan)
    "derot_residual_hz_max": 15e3,
    "derot_gain_tol": 0.10,        # derotated / input RMS must stay within +/-10 %
    "stf_fall_tail_max": None,     # samples stf_det may stay high past the STF end (None = report only)
    "chatter_is_hard": True,
    "fa_ignore_first": 1024,       # noise-floor EMA settling after reset, not counted as false alarms
    "packet_guard_post": 200,      # samples after a packet still attributed to it
    "cfo_pulse_window": 400,       # samples after the first rise to look for cfo_valid
    "ltf_result_window": 400,      # samples after the stf_det rise to look for ltf_found / ltf_miss
    "lts1_early_tol": 1,           # lts1_end may be this many samples before stf_start + 319
    "lts1_late_tol": 2,            # ... and this many after it, plus the channel span (multipath)
    "lts_pushback": 5,             # last averaged sample = lts1_end - this (LTF_PUSHBACK in ltf_avg)
    "csi_margin_db": 4.0,          # CSI may be this much worse than the noise alone allows before it is flagged
}

DEFAULT_DEBUG = {
    "stf_decision": True,          # snapshot stf_decision internals on every stf_det rise
    "floor_trace_every": 64,       # trace energy_i / floor_r every N samples (0 = off)
}

DEFAULT_PACKETIZER = {
    "payload_bytes": 1472,         # 368 samples per UDP payload
    "ifg_bytes": 12,               # Ethernet inter-frame gap
    "drop_prob": 0.0,              # probability a whole UDP payload is dropped
    "odd_prob": 0.0,               # probability 1-3 junk bytes are appended to a payload
}


@dataclass
class ScenarioConfig:
    name: str = "default"
    packets: int = 10
    snr_db: Range = field(default_factory=lambda: Range(20, 20))
    cfo_hz: Range = field(default_factory=lambda: Range(0, 0))
    channels: List[str] = field(default_factory=lambda: ["A"])
    gap_samples: Range = field(default_factory=lambda: Range(1500, 3000))
    n_data_symbols: Range = field(default_factory=lambda: Range(4, 8))
    noise_dbfs: Range = field(default_factory=lambda: Range(-50, -50))
    lead_samples: int = 3000
    tail_samples: int = 1500
    data_bits: int = 4
    grid: bool = False
    reflectors: Optional[List[Tuple[float, float, float]]] = None
    rician_k_db: Optional[float] = None
    impairments: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    packetizer: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_PACKETIZER))
    checks: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_CHECKS))
    debug: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_DEBUG))

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ScenarioConfig":
        d = dict(d)
        cfg = cls(
            name=d.pop("name", "default"),
            packets=int(d.pop("packets", 10)),
            snr_db=Range.parse(d.pop("snr_db", 20)),
            cfo_hz=Range.parse(d.pop("cfo_hz", 0)),
            channels=list(d.pop("channels", ["A"])),
            gap_samples=Range.parse(d.pop("gap_samples", [1500, 3000])),
            n_data_symbols=Range.parse(d.pop("n_data_symbols", [4, 8])),
            noise_dbfs=Range.parse(d.pop("noise_dbfs", -50)),
            lead_samples=int(d.pop("lead_samples", 3000)),
            tail_samples=int(d.pop("tail_samples", 1500)),
            data_bits=int(d.pop("data_bits", 4)),
            grid=bool(d.pop("grid", False)),
            reflectors=d.pop("reflectors", None),
            rician_k_db=d.pop("rician_k_db", None),
            impairments=dict(d.pop("impairments", {}) or {}),
            packetizer={**DEFAULT_PACKETIZER, **(d.pop("packetizer", {}) or {})},
            checks={**DEFAULT_CHECKS, **(d.pop("checks", {}) or {})},
            debug={**DEFAULT_DEBUG, **(d.pop("debug", {}) or {})},
        )
        if d:
            raise ValueError(f"unknown scenario keys: {sorted(d)}")
        return cfg

    @classmethod
    def from_yaml(cls, path: Union[str, Path]) -> "ScenarioConfig":
        import yaml
        with open(path) as f:
            return cls.from_dict(yaml.safe_load(f))

    def imp(self, key: str) -> Dict[str, Any]:
        """Impairment sub-config, {} when absent or disabled."""
        c = self.impairments.get(key) or {}
        return c if c.get("enabled", True) else {}


@dataclass
class PacketParams:
    """One packet's drawn knobs."""
    pkt_id: int
    seed: int
    snr_db: float
    cfo_hz: float
    channel: str
    gap_before: int
    n_data_symbols: int
    sfo_ppm: float = 0.0

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class Stream:
    iq: np.ndarray                              # int16, shape (N, 2): I, Q
    truths: List[PacketTruth]
    noise_regions: List[Tuple[int, int]]        # [start, end) sample ranges with no packet
    params: List[PacketParams]
    noise_rms: float
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def n_samples(self) -> int:
        return int(self.iq.shape[0])

    def to_bytes(self) -> bytes:
        """On-wire format: interleaved I, Q as signed 16-bit big-endian (I_hi I_lo Q_hi Q_lo)."""
        return self.iq.astype(">i2").tobytes()

    def complex(self) -> np.ndarray:
        return self.iq[:, 0].astype(float) + 1j * self.iq[:, 1].astype(float)


def packet_seed(stream_seed: int, idx: int) -> int:
    return int(np.random.SeedSequence([int(stream_seed), int(idx)]).generate_state(1)[0])


# --------------------------------------------------------------------------- scenario
class Scenario:
    def __init__(self, cfg: ScenarioConfig, seed: int):
        self.cfg = cfg
        self.seed = int(seed)

    # -- knob drawing -------------------------------------------------------
    def draw(self) -> Iterator[PacketParams]:
        cfg = self.cfg
        rng = np.random.default_rng(np.random.SeedSequence([self.seed, 0xD12A]))
        if cfg.grid:
            cells = list(itertools.product(cfg.snr_db.axis(), cfg.cfo_hz.axis(), cfg.channels))
            combos = [c for c in cells for _ in range(cfg.packets)]
        else:
            combos = [None] * cfg.packets
        for idx, combo in enumerate(combos):
            if combo is None:
                snr, cfo = cfg.snr_db.draw(rng), cfg.cfo_hz.draw(rng)
                ch = cfg.channels[int(rng.integers(len(cfg.channels)))]
            else:
                snr, cfo, ch = combo
            sfo_cfg = cfg.imp("sfo")
            if sfo_cfg.get("tied_to_cfo"):
                sfo = float(cfo) / CARRIER_HZ * 1e6
            elif sfo_cfg:
                sfo = Range.parse(sfo_cfg.get("ppm", 0)).draw(rng)
            else:
                sfo = 0.0
            yield PacketParams(
                pkt_id=idx, seed=packet_seed(self.seed, idx),
                snr_db=float(snr), cfo_hz=float(cfo), channel=str(ch),
                gap_before=cfg.gap_samples.draw_int(rng),
                n_data_symbols=cfg.n_data_symbols.draw_int(rng),
                sfo_ppm=float(sfo),
            )

    def _packet_impairments(self) -> list:
        imps = [Multipath(reflectors=self.cfg.reflectors, rician_k_db=self.cfg.rician_k_db), Cfo()]
        if self.cfg.imp("sfo"):
            imps.append(Sfo())
        return imps

    def _stream_stages(self, noise_rms: float, rng: np.random.Generator) -> List[StreamStage]:
        cfg = self.cfg
        stages: List[StreamStage] = [Awgn(noise_rms)]
        if c := cfg.imp("phase_noise"):
            stages.append(PhaseNoise(Range.parse(c.get("linewidth_hz", 0)).draw(rng)))
        if c := cfg.imp("iq"):
            stages.append(IqImbalance(Range.parse(c.get("gain_db", 0)).draw(rng),
                                      Range.parse(c.get("phase_deg", 0)).draw(rng)))
        if c := cfg.imp("dc"):
            stages.append(DcOffset(Range.parse(c.get("frac_fs", 0)).draw(rng)))
        if c := cfg.imp("tone"):
            amp = noise_rms * 10 ** (Range.parse(c.get("rel_db", 0)).draw(rng) / 20)
            stages.append(ToneInterferer(Range.parse(c.get("freq_hz", 1e6)).draw(rng), amp))
        if c := cfg.imp("burst"):
            amp = noise_rms * 10 ** (Range.parse(c.get("rel_db", 10)).draw(rng) / 20)
            stages.append(NoiseBurst(int(c.get("count", 5)), int(c.get("length", 200)), amp))
        stages.append(GainQuantize(clip=bool(cfg.impairments.get("clip", True))))
        return stages

    # -- build ----------------------------------------------------------------
    def build(self) -> Stream:
        cfg = self.cfg
        srng = np.random.default_rng(np.random.SeedSequence([self.seed, 0x57E4]))
        noise_rms = FULL_SCALE * 10 ** (cfg.noise_dbfs.draw(srng) / 20)
        tx = NonHtTx(cfg.data_bits)
        imps = self._packet_impairments()

        placed: List[Tuple[int, np.ndarray]] = []
        truths: List[PacketTruth] = []
        params: List[PacketParams] = []
        pos = cfg.lead_samples
        prev_start = -1
        for k, p in enumerate(self.draw()):
            prng = np.random.default_rng(p.seed)
            pkt = tx.packet(p.n_data_symbols, prng)
            truth = PacketTruth(pkt_id=p.pkt_id, seed=p.seed, stf_start=0, stf_len=160,
                                cfo_hz=p.cfo_hz, snr_db=p.snr_db, channel=p.channel,
                                n_data_symbols=p.n_data_symbols)
            x = pkt.samples
            for imp in imps:
                x = imp.apply(x, p, prng, truth)
            # scale so the packet's received power sits snr_db above the noise floor
            p_sig = np.mean(np.abs(x[: pkt.length]) ** 2)
            x = x * (noise_rms * 10 ** (p.snr_db / 20) / np.sqrt(p_sig))

            start = pos + p.gap_before if k else pos
            start = max(start, prev_start + 1, 0)
            truth.fields = {n: Field(n, start + off, ln) for n, (off, ln) in pkt.fields.items()}
            truth.stf_start = start
            placed.append((start, x))
            truths.append(truth)
            params.append(p)
            prev_start = start
            pos = start + pkt.length

        # mark overlaps
        for a, b in zip(truths, truths[1:]):
            if b.start < a.end + a.channel_span:
                a.overlapped = b.overlapped = True

        total = max(pos, max((s + x.size for s, x in placed), default=pos)) + cfg.tail_samples
        buf = np.zeros(total, dtype=complex)
        for s, x in placed:
            buf[s:s + x.size] += x
        stages = self._stream_stages(noise_rms, srng)
        for st in stages:
            buf = st.apply(buf, truths, srng)
        iq = np.stack([buf.real, buf.imag], axis=1).astype(np.int16)

        guard = int(cfg.checks.get("packet_guard_post", 200))
        busy = sorted((t.start, t.end + t.channel_span + guard) for t in truths)
        noise_regions, cur = [], 0
        for a, b in busy:
            if a > cur:
                noise_regions.append((cur, a))
            cur = max(cur, b)
        if cur < total:
            noise_regions.append((cur, total))

        quant = stages[-1]
        return Stream(iq=iq, truths=truths, noise_regions=noise_regions, params=params,
                      noise_rms=noise_rms,
                      meta={"clipped_samples": getattr(quant, "clipped_samples", 0),
                            "noise_dbfs": 20 * math.log10(noise_rms / FULL_SCALE),
                            "stages": [s.name for s in stages]})
