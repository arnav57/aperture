"""Unit test for fft_butterfly (top = fft_butterfly).

    python run.py -tb fft -top fft_butterfly -test fft_butterfly_test --no-waves

Drives a new (A, B, W) every clock and compares each result with the ideal maths:
    X = (A + B*W) / 2,   Y = (A - B*W) / 2,   W stored as round(16384 * exp(-j 2 pi turn))
Each part of X and Y must be within MAX_ERR of ideal: 0.25 LSB from rounding B*W (then halved)
plus 0.5 LSB from rounding the halving. Results are due LATENCY clocks after the inputs.

  butterfly_basic_test   hand-checkable cases (the 4-point FFT worked out on paper)
  butterfly_edge_test    all 32 twiddles of a 64-point FFT against zero / full-scale / most negative inputs
  butterfly_random_test  5000 random butterflies at random levels, all 32 twiddles

Not covered: results that do not fit in the output width (I and Q both near full scale), which wrap.
"""
import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

LATENCY = 4
W_ONE = 1 << 14              # stored value of a twiddle of 1.0
MAX_ERR = 0.75 + 1e-6
PORTS_IN = ("A_re_i", "A_im_i", "B_re_i", "B_im_i", "W_re_i", "W_im_i")
PORTS_OUT = ("X_re_o", "X_im_o", "Y_re_o", "Y_im_o")


def twiddle(turn):
    """Turn back by `turn` of a full turn, as stored in the ROM."""
    w = np.exp(-2j * np.pi * turn) * W_ONE
    return int(np.round(w.real)), int(np.round(w.imag))


def ideal(v):
    """v: (n, 6) inputs -> (n, 4) exact outputs."""
    a, b, w = v[:, 0] + 1j * v[:, 1], v[:, 2] + 1j * v[:, 3], (v[:, 4] + 1j * v[:, 5]) / W_ONE
    x, y = (a + b * w) / 2, (a - b * w) / 2
    return np.stack([x.real, x.imag, y.real, y.imag], axis=1)


def keep_in_range(v, width):
    """Drop cases whose exact result does not fit in the output."""
    out = ideal(v)
    ok = (out >= -(1 << (width - 1)) + 1).all(axis=1) & (out <= (1 << (width - 1)) - 2).all(axis=1)
    return v[ok]


async def drive(dut, vectors):
    """One vector per clock; returns the outputs seen on every clock, starting with the first drive."""
    for p in PORTS_IN:
        getattr(dut, p).value = 0
    dut.rstn_i.value = 0
    cocotb.start_soon(Clock(dut.clk_i, 6666, unit="ps").start())
    await Timer(50, "ns")
    dut.rstn_i.value = 1
    await FallingEdge(dut.clk_i)

    seen = []
    for k in range(len(vectors) + 12):
        seen.append([getattr(dut, p).value.to_signed() for p in PORTS_OUT])
        row = vectors[k] if k < len(vectors) else (0,) * 6
        for p, val in zip(PORTS_IN, row):
            getattr(dut, p).value = int(val)
        await FallingEdge(dut.clk_i)
    return np.array(seen, dtype=float)


def check(vectors, seen, log=None):
    n = len(vectors)
    exp = ideal(vectors)
    err = seen[LATENCY:LATENCY + n] - exp
    worst = float(np.abs(err).max())
    if log:
        log.info(f"{n} butterflies, worst error {worst:.3f} LSB, mean error {err.mean():+.3f} LSB")
    bad = np.flatnonzero((np.abs(err) > MAX_ERR).any(axis=1))
    if bad.size == 0:
        return
    hint = ""
    for lat in range(1, 11):
        if lat != LATENCY and np.abs(seen[lat:lat + n] - exp).max() <= MAX_ERR:
            hint = f"\n  All results are right but {lat} clocks after the inputs, expected {LATENCY}"
    k = int(bad[0])
    a_re, a_im, b_re, b_im, w_re, w_im = (int(v) for v in vectors[k])
    raise AssertionError(
        f"{bad.size}/{n} butterflies wrong, worst error {worst:.1f} LSB. First at #{k}:\n"
        f"  A=({a_re}, {a_im}) B=({b_re}, {b_im}) W=({w_re}, {w_im})\n"
        f"  got      X=({seen[LATENCY + k][0]:.0f}, {seen[LATENCY + k][1]:.0f}) Y=({seen[LATENCY + k][2]:.0f}, {seen[LATENCY + k][3]:.0f})\n"
        f"  expected X=({exp[k][0]:.2f}, {exp[k][1]:.2f}) Y=({exp[k][2]:.2f}, {exp[k][3]:.2f})" + hint)


# ------------------------------------------------------------------ stimulus
def basic_vectors():
    none, quarter = twiddle(0), twiddle(1 / 4)
    return np.array([
        (1000, 0, 1000, 0, *none),         # X = 1000, Y = 0
        (2, 0, 1, 0, *none),               # the 4-point FFT of [2, 4, 1, 1], one butterfly at a time
        (4, 0, 1, 0, *none),
        (3, 0, 5, 0, *none),
        (1, 0, 3, 0, *quarter),            # X = (1 - 3j) / 2, Y = (1 + 3j) / 2
        (0, 0, 1000, 0, *quarter),         # a quarter turn back: right -> down
        (0, 0, 0, 1000, *quarter),         # up -> right
        (300, -200, -500, 700, *twiddle(1 / 8)),
    ])


def edge_vectors(width):
    hi, lo = (1 << (width - 1)) - 1, -(1 << (width - 1))
    points = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (hi, 0), (lo, 0), (0, hi), (0, lo)]
    return np.array([(*a, *b, *twiddle(k / 64)) for k in range(32) for a in points for b in points])


def random_vectors(rng, width, n):
    """Arrows with a random angle and a random length from tiny to full scale."""
    def iq():
        length = ((1 << (width - 1)) - 2) * 2.0 ** -rng.uniform(0, width - 2, n)
        z = length * np.exp(2j * np.pi * rng.random(n))
        return np.trunc(z.real).astype(np.int64), np.trunc(z.imag).astype(np.int64)
    w = np.array([twiddle(k / 64) for k in rng.integers(0, 32, n)])
    return np.stack([*iq(), *iq(), w[:, 0], w[:, 1]], axis=1)


# ------------------------------------------------------------------ tests
@cocotb.test()
async def butterfly_basic_test(dut):
    v = basic_vectors()
    check(v, await drive(dut, v), dut._log)


@cocotb.test()
async def butterfly_edge_test(dut):
    width = len(dut.A_re_i)
    v = keep_in_range(edge_vectors(width), width)
    check(v, await drive(dut, v), dut._log)


@cocotb.test()
async def butterfly_random_test(dut):
    width = len(dut.A_re_i)
    rng = np.random.default_rng(int(getattr(cocotb, "RANDOM_SEED", 1) or 1))
    v = keep_in_range(random_vectors(rng, width, 5000), width)
    check(v, await drive(dut, v), dut._log)
