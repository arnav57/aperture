"""Block test for the CSI stage: csi_ctrl + csi_buf (top = csi).

    python run.py -tb csi -top csi -test csi_test --no-waves

The test plays the part of the FFT: 64 bins of {INT18 I, INT18 Q} with a 1 cc read delay and a done pulse.
After csi_done_o it reads slots 0..51 in random order and expects, exactly:
    slot n = bin[k mod 64] * L[k],   k = -26..-1, +1..+26,   L = the +/-1 LTF sequence of the WiFi standard
as {INT32 I, INT32 Q}. The rest of the bins (DC and the guard band) must not show up anywhere.

  csi_order_test    every bin holds its own number, so a wrong order or sign is easy to read off
  csi_channel_test  bins of the real LTF symbol through a known channel: the slots are that channel
  csi_random_test   random packets back to back, including the most negative and most positive values;
                    the FFT memory is overwritten right after csi_done_o, like the next packet would

In every run: exactly one csi_done_o pulse, 1 cc wide, within MAX_CLOCKS of fft_done_i.
"""
import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from dv.common.wifi.phy import _LTF_SEQ, USED_K, NonHtTx

L = _LTF_SEQ[USED_K + 26].real.astype(np.int64)      # +1 / -1 per slot
BIN = USED_K % 64                                    # FFT bin per slot
MAX_CLOCKS = 80
HI, LO = (1 << 17) - 1, -(1 << 17)


def signed(v, bits):
    return v - (1 << bits) if v >> (bits - 1) else v


def expected(bins):
    return bins[BIN] * L[:, None]


def check(got, bins, name, log=None):
    exp = expected(bins)
    bad = np.flatnonzero((got != exp).any(axis=1))
    if bad.size == 0:
        if log:
            log.info(f"{name}: 52/52 slots correct")
        return
    raw = bins[BIN]
    hint = ""
    if np.array_equal(np.abs(got), np.abs(exp)):
        hint = "\n  Right bins, wrong signs in slots " + str(bad.tolist())
    elif np.array_equal(got, raw):
        hint = "\n  Right order, but no sign was flipped"
    elif np.array_equal(got, exp * np.array([1, -1])) or np.array_equal(got, exp * np.array([-1, 1])):
        hint = "\n  Only one of I and Q has the right sign"
    elif np.array_equal(got, np.roll(exp, 1, axis=0)) or np.array_equal(np.abs(got[1:]), np.abs(exp[:-1])):
        hint = "\n  Everything is one slot too high"
    elif np.array_equal(np.abs(got[:-1]), np.abs(exp[1:])):
        hint = "\n  Everything is one slot too low"
    n = int(bad[0])
    raise AssertionError(f"{name}: {bad.size}/52 slots wrong. First is slot {n} (subcarrier {USED_K[n]:+d}): "
                         f"got {tuple(int(v) for v in got[n])}, expected {tuple(int(v) for v in exp[n])}{hint}")


class CsiTb:
    def __init__(self, dut):
        self.dut = dut
        self.bins = np.zeros((64, 2), np.int64)
        self.done_cycles = 0

    async def start(self):
        d = self.dut
        d.fft_done_i.value = 0
        d.fft_rd_data_i.value = 0
        d.csi_rd_addr_i.value = 0
        d.rstn_i.value = 0
        cocotb.start_soon(Clock(d.clk_i, 6666, unit="ps").start())
        await Timer(50, "ns")
        d.rstn_i.value = 1
        await FallingEdge(d.clk_i)
        cocotb.start_soon(self._fft_buf())
        cocotb.start_soon(self._count_done())
        return self

    async def _fft_buf(self):
        while True:
            await FallingEdge(self.dut.clk_i)
            i, q = (int(v) & 0x3FFFF for v in self.bins[int(self.dut.fft_rd_addr_o.value)])
            await RisingEdge(self.dut.clk_i)
            self.dut.fft_rd_data_i.value = (i << 18) | q

    async def _count_done(self):
        while True:
            await FallingEdge(self.dut.clk_i)
            self.done_cycles += int(self.dut.csi_done_o.value)

    async def run(self, bins):
        """One packet; returns (52 x 2 slots, clocks from fft_done to csi_done)."""
        self.bins = np.array(bins)
        self.done_cycles = 0
        self.dut.fft_done_i.value = 1
        await FallingEdge(self.dut.clk_i)
        self.dut.fft_done_i.value = 0
        clocks = 1
        while not int(self.dut.csi_done_o.value):
            await FallingEdge(self.dut.clk_i)
            clocks += 1
            assert clocks <= MAX_CLOCKS, f"no csi_done_o within {MAX_CLOCKS} clocks of fft_done_i"
        self.bins = np.full((64, 2), 77777)          # the next packet's FFT may start now
        got = np.zeros((52, 2), np.int64)
        for n in np.random.default_rng(clocks).permutation(52):
            self.dut.csi_rd_addr_i.value = int(n)
            await FallingEdge(self.dut.clk_i)
            assert self.dut.csi_rd_data_o.value.is_resolvable, f"slot {n} was never written (X)"
            word = int(self.dut.csi_rd_data_o.value)
            got[n] = signed(word >> 32, 32), signed(word & 0xFFFFFFFF, 32)
        assert self.done_cycles == 1, f"csi_done_o was high for {self.done_cycles} clocks, expected one 1 cc pulse"
        return got, clocks


def _rng():
    return np.random.default_rng(int(getattr(cocotb, "RANDOM_SEED", 1) or 1))


@cocotb.test()
async def csi_order_test(dut):
    tb = await CsiTb(dut).start()
    bins = np.stack([1000 + np.arange(64), 2000 + np.arange(64)], axis=1)      # bin k = (1000 + k, 2000 + k)
    got, clocks = await tb.run(bins)
    check(got, bins, "numbered bins", dut._log)
    dut._log.info(f"{clocks} clocks from fft_done_i to csi_done_o")


@cocotb.test()
async def csi_channel_test(dut):
    tb = await CsiTb(dut).start()
    h = np.array([1.0, 0.5j, -0.3])                                            # three paths, one sample apart
    s = NonHtTx.ltf_symbol()
    z = np.fft.fft(sum(h[i] * np.roll(s, i) for i in range(3))) * 500
    bins = np.stack([np.round(z.real), np.round(z.imag)], axis=1).astype(np.int64)
    got, _ = await tb.run(bins)
    check(got, bins, "LTF through a channel", dut._log)
    true = np.exp(-2j * np.pi * USED_K[:, None] * np.arange(3) / 64) @ h
    est = got[:, 0] + 1j * got[:, 1]
    est = est * (np.vdot(est, true) / np.vdot(est, est))                       # one common gain
    assert np.abs(est - true).max() < 0.01, f"slots are not the channel, worst error {np.abs(est - true).max():.3f}"


@cocotb.test()
async def csi_random_test(dut):
    tb = await CsiTb(dut).start()
    rng = _rng()
    cases = [("all most negative", np.full((64, 2), LO)), ("all most positive", np.full((64, 2), HI))]
    cases += [(f"random packet {n}", rng.integers(LO, HI + 1, (64, 2))) for n in range(20)]
    for name, bins in cases:
        got, _ = await tb.run(bins)
        check(got, bins, name)
    dut._log.info(f"{len(cases)} packets correct")
