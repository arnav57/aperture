"""Channel and receiver impairments.

Two kinds of stage:
    Impairment   applied to one packet before it is placed in the stream (multipath, CFO,
                 SFO). Each one records what it changed in that packet's PacketTruth.
    StreamStage  applied to the whole stream after packets are stitched in (AWGN at a
                 fixed noise floor, receiver phase noise, IQ imbalance, DC, interferers,
                 int16 quantisation). These model the receiver, so they are drawn once per
                 stream.

Multipath models A-F use an exponential power-delay profile with the RMS delay spreads
of the TGn models (0/15/30/50/100/150 ns); the tap layout is synthetic, not the published
TGn cluster tables. A custom reflector list (delay_ns, gain_db, phase_deg) gives a
deterministic "scene" with known H[k].
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .truth import FS, PacketTruth

TGN_RMS_NS = {"A": 0.0, "B": 15.0, "C": 30.0, "D": 50.0, "E": 100.0, "F": 150.0}
CARRIER_HZ = 2.437e9         # 2.4 GHz band, channel 6 (used when SFO is tied to CFO)
SUBCARRIER_HZ = FS / 64


class Impairment(ABC):
    name = "impairment"

    @abstractmethod
    def apply(self, x: np.ndarray, p, rng: np.random.Generator, truth: PacketTruth) -> np.ndarray:
        """Return the impaired packet. May return a longer array (channel tail)."""


class StreamStage(ABC):
    name = "stage"

    @abstractmethod
    def apply(self, x: np.ndarray, truths: List[PacketTruth], rng: np.random.Generator) -> np.ndarray:
        """Return the processed stream (same length)."""


# --------------------------------------------------------------------------- per packet
def fractional_delay_fir(delays_samples: Sequence[float], gains: Sequence[complex],
                         half_len: int = 8) -> Tuple[np.ndarray, int]:
    """Discrete channel h[n] for taps at fractional delays (windowed sinc).

    Returns (h, lead): h[lead] corresponds to delay 0, so y = conv(x, h)[lead:] keeps the
    first tap aligned with the original sample index.
    """
    dmax = max(delays_samples)
    n = np.arange(-half_len, int(math.ceil(dmax)) + half_len + 1)
    h = np.zeros(n.size, dtype=complex)
    for d, g in zip(delays_samples, gains):
        t = n - d
        w = np.where(np.abs(t) <= half_len, 0.5 * (1 + np.cos(np.pi * t / (half_len + 1))), 0.0)
        h += g * np.sinc(t) * w
    return h, half_len


class Multipath(Impairment):
    """Tapped delay line. profile in A..F, or reflectors=[(delay_ns, gain_db, phase_deg), ...]."""
    name = "multipath"

    def __init__(self, reflectors: Optional[List[Tuple[float, float, float]]] = None,
                 tap_spacing_ns: float = 10.0, span_rms: float = 5.0, rician_k_db: Optional[float] = None):
        self.reflectors = reflectors
        self.tap_spacing_ns = tap_spacing_ns
        self.span_rms = span_rms
        self.rician_k_db = rician_k_db

    def taps(self, profile: str, rng: np.random.Generator) -> Tuple[np.ndarray, np.ndarray]:
        if profile == "custom":
            if not self.reflectors:
                raise ValueError("channel 'custom' needs a reflector list")
            d = np.array([r[0] for r in self.reflectors], dtype=float)
            g = np.array([10 ** (r[1] / 20) * np.exp(1j * np.deg2rad(r[2])) for r in self.reflectors])
        else:
            rms = TGN_RMS_NS[profile]
            if rms == 0.0:
                return np.array([0.0]), np.array([1.0 + 0j])
            d = np.arange(0.0, self.span_rms * rms + 1e-9, self.tap_spacing_ns)
            pdp = np.exp(-d / rms)
            g = np.sqrt(pdp / 2) * (rng.standard_normal(d.size) + 1j * rng.standard_normal(d.size))
            if self.rician_k_db is not None:
                k = 10 ** (self.rician_k_db / 10)
                los = np.sqrt(k / (k + 1) * pdp[0]) * np.exp(1j * rng.uniform(0, 2 * np.pi))
                g[0] = los + g[0] / np.sqrt(k + 1)
        g = g / np.sqrt(np.sum(np.abs(g) ** 2))
        return d, g

    def apply(self, x, p, rng, truth):
        d_ns, g = self.taps(p.channel, rng)
        d_s = d_ns * 1e-9 * FS
        truth.taps = [(float(dn), float(gi.real), float(gi.imag)) for dn, gi in zip(d_ns, g)]
        k = np.array([k for k in range(-26, 27) if k != 0])
        H = (g[None, :] * np.exp(-2j * np.pi * k[:, None] * SUBCARRIER_HZ * d_ns[None, :] * 1e-9)).sum(axis=1)
        truth.H = [(float(h.real), float(h.imag)) for h in H]
        if d_ns.size == 1 and d_ns[0] == 0.0:
            truth.channel_span = 0
            return x * g[0]
        h, lead = fractional_delay_fir(d_s, g)
        span = int(math.ceil(d_s.max()))
        truth.channel_span = span
        truth.stf_len = max(0, truth.stf_len - span)
        y = np.convolve(x, h)[lead:lead + x.size + span]
        return y


class Cfo(Impairment):
    name = "cfo"

    def apply(self, x, p, rng, truth):
        truth.cfo_hz = p.cfo_hz
        n = np.arange(x.size)
        return x * np.exp(1j * (2 * np.pi * p.cfo_hz * n / FS + rng.uniform(0, 2 * np.pi)))


class Sfo(Impairment):
    """Sampling-frequency offset by linear-interpolation resampling."""
    name = "sfo"

    def apply(self, x, p, rng, truth):
        ppm = p.sfo_ppm
        truth.sfo_ppm = ppm
        if ppm == 0.0:
            return x
        t = np.arange(x.size) * (1.0 + ppm * 1e-6)
        t = t[t <= x.size - 1]
        src = np.arange(x.size)
        y = np.interp(t, src, x.real) + 1j * np.interp(t, src, x.imag)
        return np.concatenate([y, np.zeros(x.size - y.size, dtype=complex)])


# --------------------------------------------------------------------------- stream level
class Awgn(StreamStage):
    name = "awgn"

    def __init__(self, noise_rms: float):
        self.noise_rms = noise_rms

    def apply(self, x, truths, rng):
        s = self.noise_rms / np.sqrt(2)
        return x + s * (rng.standard_normal(x.size) + 1j * rng.standard_normal(x.size))


class PhaseNoise(StreamStage):
    """Wiener phase noise with the given 3 dB linewidth."""
    name = "phase_noise"

    def __init__(self, linewidth_hz: float):
        self.linewidth_hz = linewidth_hz

    def apply(self, x, truths, rng):
        if self.linewidth_hz <= 0:
            return x
        sigma = np.sqrt(2 * np.pi * self.linewidth_hz / FS)
        return x * np.exp(1j * np.cumsum(sigma * rng.standard_normal(x.size)))


class IqImbalance(StreamStage):
    name = "iq_imbalance"

    def __init__(self, gain_db: float, phase_deg: float):
        g = 10 ** (gain_db / 20)
        phi = np.deg2rad(phase_deg)
        self.k1 = (1 + g * np.exp(-1j * phi)) / 2
        self.k2 = (1 - g * np.exp(1j * phi)) / 2

    def apply(self, x, truths, rng):
        return self.k1 * x + self.k2 * np.conj(x)


class DcOffset(StreamStage):
    """DC offset as a fraction of int16 full scale."""
    name = "dc"

    def __init__(self, frac_fs: float, phase_deg: float = 45.0):
        self.dc = frac_fs * 32767 * np.exp(1j * np.deg2rad(phase_deg))

    def apply(self, x, truths, rng):
        return x + self.dc


class ToneInterferer(StreamStage):
    """Continuous-wave tone over the whole stream, level relative to the noise floor."""
    name = "tone"

    def __init__(self, freq_hz: float, amp: float):
        self.freq_hz = freq_hz
        self.amp = amp

    def apply(self, x, truths, rng):
        n = np.arange(x.size)
        return x + self.amp * np.exp(1j * (2 * np.pi * self.freq_hz * n / FS + rng.uniform(0, 2 * np.pi)))


class NoiseBurst(StreamStage):
    """Short bursts of extra white noise at random positions (false-alarm stress)."""
    name = "burst"

    def __init__(self, count: int, length: int, amp: float):
        self.count, self.length, self.amp = count, length, amp

    def apply(self, x, truths, rng):
        y = x.copy()
        for _ in range(self.count):
            s = int(rng.integers(0, max(1, x.size - self.length)))
            n = self.amp / np.sqrt(2) * (rng.standard_normal(self.length) + 1j * rng.standard_normal(self.length))
            y[s:s + self.length] += n[: y[s:s + self.length].size]
        return y


class GainQuantize(StreamStage):
    """Round to int16 grid; saturate (clip=True) or wrap (clip=False, models overflow)."""
    name = "quantize"

    def __init__(self, clip: bool = True):
        self.clip = clip
        self.clipped_samples = 0

    def apply(self, x, truths, rng):
        re, im = np.round(x.real), np.round(x.imag)
        over = (np.abs(re) > 32767) | (np.abs(im) > 32767)
        self.clipped_samples = int(over.sum())
        if self.clip:
            re, im = np.clip(re, -32768, 32767), np.clip(im, -32768, 32767)
        else:
            re = ((re + 32768) % 65536) - 32768
            im = ((im + 32768) % 65536) - 32768
        return re + 1j * im
