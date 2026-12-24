"""Unit test for ltf_ccf (top = ltf_ccf).

    python run.py -tb ltf -top ltf_ccf -test ltf_ccf_test

Drives noise + one clean non-HT packet (no CFO, as if already derotated) with random gaps between
samples (including back-to-back samples), then checks, per input sample:
  - ccf_re/ccf_im, E64, |c|^2 and above_o equal the defining equations
        c[n] = sum_k y[n-63+k] conj(s[k]),  E64 = sum |y|^2 over the window
        above[n] = |c[n]|^2 + |c[n-1]|^2 + |c[n-2]|^2 > 63 E64[n]   (3 samples: multipath smears the peak)
  - exactly one ccf_valid_o and one metric_valid_o pulse per input sample (alignment)
  - the metric peaks at the end of LTS0 and LTS1 (packet start + 255 / + 319) and above_o fires there
"""
import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

from dv.common.wifi.phy import NonHtTx

L = NonHtTx.ltf_symbol()
SR = np.where(L.real > 0, 1, -1).astype(np.int64)
SI = np.where(np.abs(L.imag) < 1e-12, 0, np.where(L.imag > 0, 1, -1)).astype(np.int64)

LEAD, TAIL = 400, 300
AMP, SNR_DB = 6000.0, 25.0


def make_stimulus(rng):
    pkt = NonHtTx().packet(2, rng).samples * AMP
    x = np.concatenate([np.zeros(LEAD), pkt, np.zeros(TAIL)]).astype(complex)
    sigma = AMP * 10 ** (-SNR_DB / 20) / np.sqrt(2)
    x += sigma * (rng.standard_normal(x.size) + 1j * rng.standard_normal(x.size))
    i = np.clip(np.round(x.real), -32767, 32767).astype(np.int64)
    q = np.clip(np.round(x.imag), -32767, 32767).astype(np.int64)
    return i, q


def reference(i, q):
    n = i.size
    ip = np.concatenate([np.zeros(64, np.int64), i])     # the delay line resets to zero
    qp = np.concatenate([np.zeros(64, np.int64), q])
    re = np.zeros(n, np.int64); im = np.zeros(n, np.int64); e = np.zeros(n, np.int64)
    for k in range(n):
        wi, wq = ip[k + 1:k + 65], qp[k + 1:k + 65]       # y[n-63 .. n]
        re[k] = SR @ wi + SI @ wq
        im[k] = SR @ wq - SI @ wi
        e[k] = int(np.sum(wi * wi + wq * wq))
    mag = re * re + im * im
    mag3 = mag + np.r_[0, mag[:-1]] + np.r_[0, 0, mag[:-2]]   # last 3 valid samples
    return re, im, e, mag, mag3 > 63 * e


@cocotb.test()
async def ltf_ccf_test(dut):
    rng = np.random.default_rng(int(cocotb.RANDOM_SEED) if hasattr(cocotb, "RANDOM_SEED") else 1)
    i, q = make_stimulus(rng)
    r_re, r_im, r_e, r_mag, r_above = reference(i, q)

    cocotb.start_soon(Clock(dut.clk_i, 6666, unit="ps").start())
    dut.IQ_valid_i.value = 0
    dut.I_i.value = 0
    dut.Q_i.value = 0
    dut.rstn_i.value = 0
    await Timer(50, "ns")
    dut.rstn_i.value = 1

    ccf, met = [], []

    async def monitor():
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if int(dut.ccf_valid_o.value):
                ccf.append((dut.ccf_re_o.value.to_signed(), dut.ccf_im_o.value.to_signed()))
            if int(dut.metric_valid_o.value):
                met.append((int(dut.mag_sq_o.value), int(dut.energy_o.value), int(dut.above_o.value)))

    cocotb.start_soon(monitor())

    for k in range(i.size):
        await FallingEdge(dut.clk_i)
        dut.I_i.value = int(i[k])
        dut.Q_i.value = int(q[k])
        dut.IQ_valid_i.value = 1
        gap = int(rng.integers(0, 7))                     # 0 = next sample on the very next cycle
        await FallingEdge(dut.clk_i)
        dut.IQ_valid_i.value = 0
        for _ in range(gap):
            await FallingEdge(dut.clk_i)
    for _ in range(40):
        await FallingEdge(dut.clk_i)

    n = i.size
    assert len(ccf) == n, f"{len(ccf)} ccf_valid pulses for {n} samples"
    assert len(met) == n, f"{len(met)} metric_valid pulses for {n} samples"

    got_re = np.array([c[0] for c in ccf]); got_im = np.array([c[1] for c in ccf])
    got_mag = np.array([m[0] for m in met], dtype=object); got_e = np.array([m[1] for m in met], dtype=object)
    got_above = np.array([m[2] for m in met], dtype=bool)

    for name, got, exp in (("ccf_re", got_re, r_re), ("ccf_im", got_im, r_im),
                           ("energy", got_e, r_e), ("mag_sq", got_mag, r_mag)):
        bad = np.flatnonzero(got.astype(object) != exp.astype(object))
        assert bad.size == 0, f"{name}: {bad.size} mismatches, first at sample {bad[0]}: got {got[bad[0]]}, expected {exp[bad[0]]}"
    bad = np.flatnonzero(got_above != r_above)
    assert bad.size == 0, f"above_o: {bad.size} mismatches, first at sample {bad[0]}"

    metric = r_mag / np.maximum(r_e * 126, 1)
    win = slice(LEAD + 150, LEAD + 330)
    top2 = sorted(np.argsort(metric[win])[-2:] + LEAD + 150)
    dut._log.info(f"metric peaks at packet+{top2[0] - LEAD} and +{top2[1] - LEAD}: "
                  f"{metric[top2[0]]:.3f}, {metric[top2[1]]:.3f}; above_o fired at "
                  f"{[int(x) - LEAD for x in np.flatnonzero(got_above)]}")
    assert [t - LEAD for t in top2] == [255, 319], f"peaks at {[t - LEAD for t in top2]}, expected [255, 319]"
    assert got_above[LEAD + 255] and got_above[LEAD + 319], "above_o did not fire at the LTF peaks"
