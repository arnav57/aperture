"""Non-HT (802.11a/g legacy) OFDM preamble + payload generator, 20 MSPS complex baseband.

Built from IEEE 802.11-2020 clause 17 tables:
    L-STF  160 samples: 12 subcarriers (every 4th), 16-sample periodic
    L-LTF  160 samples: 32-sample GI2 + 2 x 64-sample symbols
    L-SIG   80 samples: BPSK symbol with pilots (random bits, not a decodable SIGNAL field)
    DATA    80 samples/symbol: random QAM on 48 data subcarriers + 4 pilots

DATA and SIG carry random symbols, not coded PSDU bits. The STF/LTF are exact, which is
what the STF detector and CFO estimator care about. Scaling gives every field unit
average power (same convention as the standard's normalisation).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

import numpy as np

from .truth import LTF_GI_LEN, LTF_SYM_LEN, SIG_LEN, STF_LEN, SYM_LEN

NFFT = 64
N_USED = 52

# k = -26 .. 26 (53 entries, DC in the middle)
_STF_SEQ = np.array([
    0, 0, 1+1j, 0, 0, 0, -1-1j, 0, 0, 0, 1+1j, 0, 0, 0, -1-1j, 0, 0, 0, -1-1j, 0, 0, 0, 1+1j, 0, 0, 0,
    0,
    0, 0, 0, -1-1j, 0, 0, 0, -1-1j, 0, 0, 0, 1+1j, 0, 0, 0, 1+1j, 0, 0, 0, 1+1j, 0, 0, 0, 1+1j, 0, 0,
]) * np.sqrt(13 / 6)

_LTF_SEQ = np.array([
    1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1,
    0,
    1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1,
], dtype=complex)

assert _STF_SEQ.size == 53 and _LTF_SEQ.size == 53

PILOT_K = np.array([-21, -7, 7, 21])
PILOT_BASE = np.array([1, 1, 1, -1], dtype=float)
DATA_K = np.array([k for k in range(-26, 27) if k != 0 and k not in PILOT_K])
USED_K = np.array([k for k in range(-26, 27) if k != 0])
assert DATA_K.size == 48


def _pilot_polarity() -> np.ndarray:
    """127-long pilot polarity sequence: scrambler x^7+x^4+1 from the all-ones state, 1 -> -1, 0 -> +1."""
    state = [1] * 7
    out = []
    for _ in range(127):
        bit = state[6] ^ state[3]          # x^7 + x^4
        out.append(-1 if bit else 1)
        state = [bit] + state[:6]
    return np.array(out, dtype=float)


PILOT_POLARITY = _pilot_polarity()


def _ofdm(seq53: np.ndarray) -> np.ndarray:
    """53-entry (k=-26..26) frequency vector -> 64 time samples, unit power for 52 unit carriers."""
    bins = np.zeros(NFFT, dtype=complex)
    for i, k in enumerate(range(-26, 27)):
        bins[k % NFFT] = seq53[i]
    return np.fft.ifft(bins) * NFFT / np.sqrt(N_USED)


def _qam(bits_per_sym: int, n: int, rng: np.random.Generator) -> np.ndarray:
    if bits_per_sym == 1:
        return rng.choice([-1.0, 1.0], n).astype(complex)
    m = int(round(np.sqrt(2 ** bits_per_sym)))
    levels = np.arange(-(m - 1), m, 2, dtype=float)
    pts = rng.choice(levels, n) + 1j * rng.choice(levels, n)
    return pts / np.sqrt(np.mean(np.abs(levels) ** 2) * 2)


@dataclass
class TxPacket:
    samples: np.ndarray                 # complex128, unit average power
    fields: Dict[str, tuple]            # name -> (offset from packet start, length)

    @property
    def length(self) -> int:
        return self.samples.size


class NonHtTx:
    """Builds one non-HT packet at 20 MSPS."""

    def __init__(self, data_bits_per_subcarrier: int = 4):
        self.bps = data_bits_per_subcarrier   # 1=BPSK, 2=QPSK, 4=16-QAM, 6=64-QAM

    @staticmethod
    def stf() -> np.ndarray:
        sym = _ofdm(_STF_SEQ)
        return np.tile(sym, 3)[:STF_LEN]

    @staticmethod
    def ltf() -> np.ndarray:
        sym = _ofdm(_LTF_SEQ)
        return np.concatenate([sym[-LTF_GI_LEN:], sym, sym])

    @staticmethod
    def ltf_symbol() -> np.ndarray:
        return _ofdm(_LTF_SEQ)

    def _symbol(self, data48: np.ndarray, pilot_index: int) -> np.ndarray:
        seq = np.zeros(53, dtype=complex)
        seq[DATA_K + 26] = data48
        seq[PILOT_K + 26] = PILOT_BASE * PILOT_POLARITY[pilot_index % 127]
        sym = _ofdm(seq)
        return np.concatenate([sym[-16:], sym])

    def sig(self, rng: np.random.Generator) -> np.ndarray:
        return self._symbol(_qam(1, 48, rng), 0)

    def data(self, n_sym: int, rng: np.random.Generator) -> np.ndarray:
        if n_sym == 0:
            return np.zeros(0, dtype=complex)
        return np.concatenate([self._symbol(_qam(self.bps, 48, rng), n + 1) for n in range(n_sym)])

    def packet(self, n_data_symbols: int, rng: np.random.Generator) -> TxPacket:
        parts = [("STF", self.stf()), ("LTF", self.ltf()), ("SIG", self.sig(rng)),
                 ("DATA", self.data(n_data_symbols, rng))]
        x = np.concatenate([p for _, p in parts])
        fields = {
            "STF": (0, STF_LEN),
            "LTF_GI": (STF_LEN, LTF_GI_LEN),
            "LTF1": (STF_LEN + LTF_GI_LEN, LTF_SYM_LEN),
            "LTF2": (STF_LEN + LTF_GI_LEN + LTF_SYM_LEN, LTF_SYM_LEN),
            "SIG": (STF_LEN + 2 * 80, SIG_LEN),
        }
        base = STF_LEN + 160 + SIG_LEN
        for n in range(n_data_symbols):
            fields[f"DATA{n}"] = (base + n * SYM_LEN, SYM_LEN)
        return TxPacket(samples=x, fields=fields)
