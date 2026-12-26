"""Block test for the 64-point FFT (top = fft).

    python run.py -tb fft -top fft -test fft_test --no-waves

The test plays the part of ltf_avg: a 64 x {INT16 I, INT16 Q} memory with a 1 cc read delay and a start
pulse. After fft_done_o it reads all 64 bins back in random order (1 cc read delay) and compares them with
    bin[k] = numpy.fft.fft(samples)[k] / 16
Functional check against ideal maths, not a copy of the RTL: each bin may be off by a few LSB of rounding
plus a small fraction of the largest bin (14-bit twiddles).

  fft_basic_test    one nonzero sample, steady input, and pure tones: exactly one bin lights up
  fft_lts_test      the real LTF symbol, clean and through random multipath, strong to weak
  fft_random_test   random samples at levels from near full scale to a few LSB
  fft_restart_test  back-to-back packets; the source memory changing after the copy and a start pulse
                    in the middle of a transform must not disturb the result

In every transform: exactly one fft_done_o pulse, 1 cc wide, within MAX_CLOCKS of the start.
"""
import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from dv.common.wifi.phy import NonHtTx

N = 64
SCALE = 16                   # bins come out as FFT / 16 (x4 on the way in, /64 over 6 rounds)
MAX_CLOCKS = 2600            # 20 us at 130 MHz: the shortest gap between two packets' LTFs


# ------------------------------------------------------------------ stimulus
def to_iq(z):
    """Complex array -> (64, 2) int16 samples."""
    return np.stack([np.round(z.real), np.round(z.imag)], axis=1).astype(np.int64)


def tone(k, amp):
    return to_iq(amp * np.exp(2j * np.pi * k * np.arange(N) / N))


def impulse(n, amp):
    z = np.zeros(N, complex)
    z[n] = amp
    return to_iq(z)


def lts(rng, rms, taps):
    """The LTF symbol through a random channel with `taps` taps (1 = clean)."""
    s = NonHtTx.ltf_symbol()
    s = s / np.sqrt(np.mean(np.abs(s) ** 2))
    h = (rng.standard_normal(taps) + 1j * rng.standard_normal(taps)) * np.exp(-np.arange(taps) / 1.5)
    h /= np.linalg.norm(h)
    return to_iq(rms * sum(h[i] * np.roll(s, i) for i in range(taps)))


# ------------------------------------------------------------------ checks
def check(got, x, name, log=None):
    exp = np.fft.fft(x[:, 0] + 1j * x[:, 1]) / SCALE
    err = np.abs(got - exp)
    tol = 6 + 2e-4 * np.abs(exp).max()
    if log:
        p_err = np.mean(err ** 2)
        snr = 10 * np.log10(np.mean(np.abs(exp) ** 2) / p_err) if p_err > 0 else float("inf")
        log.info(f"{name}: worst bin error {err.max():.1f} LSB (allowed {tol:.1f}), output SNR {snr:.1f} dB")
    bad = np.flatnonzero(err > tol)
    if bad.size == 0:
        return
    rev = [int(f"{i:06b}"[::-1], 2) for i in range(N)]
    looks = {"in bit-reversed order": exp[rev],
             "mirrored, bin k at -k (twiddles turning the wrong way?)": exp[-np.arange(N)],
             "2x too big": exp * 2, "2x too small": exp / 2,
             "shifted by one address (read delay?)": np.roll(exp, 1), "shifted by one address the other way": np.roll(exp, -1)}
    hint = "".join(f"\n  The bins look right but {what}" for what, alt in looks.items()
                   if np.abs(got - alt).max() <= 2 * tol)
    k = int(bad[0])
    raise AssertionError(f"{name}: {bad.size}/64 bins wrong. First is bin {k}: got {got[k]:.0f}, expected {exp[k]:.1f}, "
                         f"allowed error {tol:.1f}{hint}")


# ------------------------------------------------------------------ driver
class FftTb:
    def __init__(self, dut):
        self.dut = dut
        self.mem = np.zeros((N, 2), np.int64)      # what ltf_avg would hold
        self.done_cycles = 0

    async def start(self):
        d = self.dut
        d.ltf_averaged_i.value = 0
        d.lts_rd_data_i.value = 0
        d.bin_rd_addr_i.value = 0
        d.rstn_i.value = 0
        cocotb.start_soon(Clock(d.clk_i, 6666, unit="ps").start())
        await Timer(50, "ns")
        d.rstn_i.value = 1
        await FallingEdge(d.clk_i)
        cocotb.start_soon(self._ltf_avg())
        cocotb.start_soon(self._count_done())
        return self

    async def _ltf_avg(self):
        """Clocked read, like ltf_avg: data for the address seen at a rising edge comes out after it."""
        while True:
            await FallingEdge(self.dut.clk_i)
            i, q = (int(v) & 0xFFFF for v in self.mem[int(self.dut.lts_rd_ptr_o.value)])
            await RisingEdge(self.dut.clk_i)
            self.dut.lts_rd_data_i.value = (i << 16) | q

    async def _count_done(self):
        while True:
            await FallingEdge(self.dut.clk_i)
            self.done_cycles += int(self.dut.fft_done_o.value)

    async def pulse_start(self):
        self.dut.ltf_averaged_i.value = 1
        await FallingEdge(self.dut.clk_i)
        self.dut.ltf_averaged_i.value = 0

    async def transform(self, x, disturb=False):
        """Run one FFT; returns (64 complex bins, clocks from start to done).
        disturb: overwrite the source memory after the copy and pulse start again mid-transform."""
        self.mem = np.array(x)
        self.done_cycles = 0
        await self.pulse_start()
        clocks = 1
        while not int(self.dut.fft_done_o.value):
            if disturb and clocks == 100:
                self.mem = np.full((N, 2), 12345)
            if disturb and clocks == 600:
                self.dut.ltf_averaged_i.value = 1
            if disturb and clocks == 601:
                self.dut.ltf_averaged_i.value = 0
            await FallingEdge(self.dut.clk_i)
            clocks += 1
            assert clocks <= MAX_CLOCKS, f"no fft_done_o within {MAX_CLOCKS} clocks of the start"
        bins = await self.read_bins()
        assert self.done_cycles == 1, f"fft_done_o was high for {self.done_cycles} clocks, expected a single 1 cc pulse"
        return bins, clocks

    async def read_bins(self):
        """First address goes out on the done cycle itself, then one per clock in random order."""
        got = np.zeros(N, complex)
        for k in np.random.default_rng(0).permutation(N):
            self.dut.bin_rd_addr_i.value = int(k)
            await FallingEdge(self.dut.clk_i)
            assert self.dut.bin_rd_data_o.value.is_resolvable, f"bin_rd_data_o is X/Z for bin {k}"
            word = int(self.dut.bin_rd_data_o.value)
            i, q = word >> 18, word & 0x3FFFF
            got[k] = complex(i - (1 << 18) if i >> 17 else i, q - (1 << 18) if q >> 17 else q)
        return got


def _rng():
    return np.random.default_rng(int(getattr(cocotb, "RANDOM_SEED", 1) or 1))


# ------------------------------------------------------------------ tests
@cocotb.test()
async def fft_basic_test(dut):
    tb = await FftTb(dut).start()
    cases = [(f"one sample at {n}", impulse(n, 16000)) for n in (0, 1, 37)]
    cases += [(f"tone {k}", tone(k, 16000)) for k in (0, 1, 2, 5, 16, 32, 38, 63)]
    for name, x in cases:
        bins, clocks = await tb.transform(x)
        check(bins, x, name, dut._log)
        if name.startswith("tone"):
            k = int(name.split()[1])
            assert int(np.argmax(np.abs(bins))) == k, f"{name} lit up bin {int(np.argmax(np.abs(bins)))}"
    dut._log.info(f"{clocks} clocks from start to done")


@cocotb.test()
async def fft_lts_test(dut):
    tb = await FftTb(dut).start()
    rng = _rng()
    for rms in (8000, 2000, 500, 100):
        for taps in (1, 4, 8):
            x = lts(rng, rms, taps)
            bins, _ = await tb.transform(x)
            check(bins, x, f"LTF, rms {rms}, {taps} taps", dut._log)


@cocotb.test()
async def fft_random_test(dut):
    tb = await FftTb(dut).start()
    rng = _rng()
    for top in (32700, 32700, 8000, 1000, 100, 5):
        z = top * np.sqrt(rng.random(N)) * np.exp(2j * np.pi * rng.random(N))    # fills a circle of radius `top`
        x = np.trunc(np.stack([z.real, z.imag], axis=1)).astype(np.int64)
        bins, _ = await tb.transform(x)
        check(bins, x, f"random, up to {top}", dut._log)


@cocotb.test()
async def fft_restart_test(dut):
    tb = await FftTb(dut).start()
    rng = _rng()
    for n in range(4):
        x = lts(rng, 3000, 4)
        bins, _ = await tb.transform(x, disturb=bool(n % 2))     # the next start follows straight after readout
        check(bins, x, f"packet {n}" + (" (disturbed)" if n % 2 else ""), dut._log)
    for _ in range(300):
        await FallingEdge(dut.clk_i)
    check(await tb.read_bins(), x, "last packet read again 300 clocks later", dut._log)
