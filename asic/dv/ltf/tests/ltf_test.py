"""Chained unit test for the LTF stage: ltf_ccf + ltf_samp + ltf_buf + ltf_avg (top = ltf).

    python run.py -tb ltf -top ltf -test ltf_test

stf_det_i is driven by the test (as stf_fsm's FOUND pulse would be, ~48 samples into the STF).
Samples arrive every 6-9 clocks, like 20 MSPS on the 150 MHz datapath clock. Functional checks only:

  ltf_clean_test        two clean packets: one ltf_found each, lts1_end = pkt+319, lts0_end = pkt+255
  ltf_false_peak_test   a lone LTF symbol (no partner) inside the search window before the real LTF:
                        ltf_samp drops it and still reports the real LTS0/LTS1
  ltf_no_partner_test   a lone LTF symbol and nothing after it: ltf_miss
  ltf_multipath_test    two equal-ish paths 2 samples apart: no single-sample peak reaches 0.5, the 3-sample
                        sum does. LTF still found, up to 2 samples late
  ltf_noise_test        noise only: one ltf_miss ~300 samples after stf_det; a second stf_det during the
                        search is ignored
  ltf_avg_test          averaged LTS readout for two packets: one window that wraps around the circular
                        buffer, one that does not, and one loud enough that LTS0 + LTS1 needs 17 bits

Averaging: after every ltf_found there must be one lts_rd_ready_o pulse, and then
    lts_rd_data_o[k] = { (I[a+k] + I[a+64+k]) >> 1, (Q[a+k] + Q[a+64+k]) >> 1 },  a = lts1_end - 127 - PUSHBACK
one clock after lts_rd_ptr_i = k. It is read in random order while samples keep arriving. No ready after a miss.

In every test, ltf_found / ltf_miss are 1-cycle pulses and there is exactly one answer per search.
"""
import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

from dv.common.wifi.phy import NonHtTx

AMP, SNR_DB = 6000.0, 25.0
FOUND_OFFSET = 48            # stf_fsm FOUND lands ~46-50 samples into the STF
SEARCH_MAX = 300             # ltf_samp gives up this many samples after stf_det
PUSHBACK = 5                 # last averaged sample = lts1_end - PUSHBACK (LTF_PUSHBACK in ltf_avg)

L = NonHtTx.ltf_symbol()
SR = np.where(L.real > 0, 1, -1).astype(np.int64)
SI = np.where(np.abs(L.imag) < 1e-12, 0, np.where(L.imag > 0, 1, -1)).astype(np.int64)


# ------------------------------------------------------------------ stimulus
def noise(rng, n):
    sigma = AMP * 10 ** (-SNR_DB / 20) / np.sqrt(2)
    return sigma * (rng.standard_normal(n) + 1j * rng.standard_normal(n))


def packet(rng):
    return NonHtTx().packet(2, rng).samples * AMP


def lone_lts(pkt):
    """One LTF symbol at the same level as the packet's own LTF."""
    ref = pkt[192:256]
    return L / np.sqrt(np.mean(np.abs(L) ** 2)) * np.sqrt(np.mean(np.abs(ref) ** 2))


def place(x, start, sig):
    x[start:start + sig.size] += sig


def quantize(x):
    i = np.clip(np.round(x.real), -32767, 32767).astype(np.int64)
    q = np.clip(np.round(x.imag), -32767, 32767).astype(np.int64)
    return i, q


def ref_above(i, q, nsum=3):
    """above_o per sample from the defining equation (to confirm the stimulus does what we want).
    nsum: how many |c|^2 samples are summed (3 = the RTL, 1 = single-sample peak)."""
    ip = np.concatenate([np.zeros(64, np.int64), i])
    qp = np.concatenate([np.zeros(64, np.int64), q])
    mag, e = np.zeros(i.size, np.int64), np.zeros(i.size, np.int64)
    for k in range(i.size):
        wi, wq = ip[k + 1:k + 65], qp[k + 1:k + 65]
        re = SR @ wi + SI @ wq
        im = SR @ wq - SI @ wi
        mag[k] = re * re + im * im
        e[k] = np.sum(wi * wi + wq * wq)
    total = sum(np.concatenate([np.zeros(d, np.int64), mag[:mag.size - d]]) for d in range(nsum))
    return total > 63 * e


# ------------------------------------------------------------------ driver / monitor
def _s16(v):
    return v - 65536 if v & 0x8000 else v


async def run_ltf(dut, i, q, stf_det_at, rng, readouts=None):
    """Drive the samples; pulse stf_det_i (1 cycle) together with the samples in stf_det_at.
    readouts: list that gets (cycle, I[64], Q[64]) for every lts_rd_ready_o pulse.
    Returns [(kind, sample_idx_of_last_input, cycle, lts0, lts1)] and the max pulse width seen."""
    cocotb.start_soon(Clock(dut.clk_i, 6666, unit="ps").start())
    dut.IQ_valid_i.value = 0
    dut.I_i.value = 0
    dut.Q_i.value = 0
    dut.stf_det_i.value = 0
    dut.lts_rd_ptr_i.value = 0
    dut.rstn_i.value = 0
    await Timer(50, "ns")
    dut.rstn_i.value = 1

    events, state = [], {"n": 0, "cyc": 0, "width": {"found": 0, "miss": 0}, "run": {"found": 0, "miss": 0}}

    async def monitor():
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            state["cyc"] += 1
            for kind, sig in (("found", dut.ltf_found_o), ("miss", dut.ltf_miss_o)):
                if int(sig.value):
                    state["run"][kind] += 1
                    state["width"][kind] = max(state["width"][kind], state["run"][kind])
                    if state["run"][kind] == 1:
                        events.append((kind, state["n"] - 1, state["cyc"],
                                       int(dut.lts0_end_o.value), int(dut.lts1_end_o.value)))
                else:
                    state["run"][kind] = 0

    async def reader():
        """On each ready pulse, read all 64 averaged samples in random order (clocked read: 1 cc)."""
        while True:
            await RisingEdge(dut.lts_rd_ready_o)
            cyc = state["cyc"]
            order = [int(k) for k in np.random.default_rng(cyc).permutation(64)]
            got_i, got_q = np.zeros(64, np.int64), np.zeros(64, np.int64)
            await FallingEdge(dut.clk_i)
            for k in order:
                dut.lts_rd_ptr_i.value = k
                await FallingEdge(dut.clk_i)
                assert dut.lts_rd_data_o.value.is_resolvable, f"lts_rd_data_o is X/Z at address {k}"
                word = int(dut.lts_rd_data_o.value)
                got_i[k], got_q[k] = _s16(word >> 16), _s16(word & 0xFFFF)
            if readouts is not None:
                readouts.append((cyc, got_i, got_q))

    cocotb.start_soon(monitor())
    cocotb.start_soon(reader())
    pulses = set(int(s) for s in stf_det_at)
    for k in range(i.size):
        await FallingEdge(dut.clk_i)
        dut.I_i.value = int(i[k])
        dut.Q_i.value = int(q[k])
        dut.IQ_valid_i.value = 1
        dut.stf_det_i.value = int(k in pulses)
        state["n"] = k + 1
        await FallingEdge(dut.clk_i)
        dut.IQ_valid_i.value = 0
        dut.stf_det_i.value = 0
        for _ in range(int(rng.integers(5, 9))):     # 7-10 clocks per sample
            await FallingEdge(dut.clk_i)
    for _ in range(100):
        await FallingEdge(dut.clk_i)
    assert state["width"]["found"] <= 1, f"ltf_found_o held {state['width']['found']} cycles (expected a 1-cycle pulse)"
    assert state["width"]["miss"] <= 1, f"ltf_miss_o held {state['width']['miss']} cycles (expected a 1-cycle pulse)"
    for e in events:
        dut._log.info(f"ltf_{e[0]} after input sample {e[1]}: lts0_end={e[3]} lts1_end={e[4]}")
    return events


def _rng():
    return np.random.default_rng(int(getattr(cocotb, "RANDOM_SEED", 1) or 1))


def _found(events):
    return [e for e in events if e[0] == "found"]


def _miss(events):
    return [e for e in events if e[0] == "miss"]


def expected_avg(i, q, lts1, pushback=PUSHBACK):
    a = lts1 - 127 - pushback
    return (i[a:a + 64] + i[a + 64:a + 128]) >> 1, (q[a:a + 64] + q[a + 64:a + 128]) >> 1


def check_avg(readouts, found, i, q):
    """One readout per ltf_found, equal to the average of the two LTS taken straight from the input."""
    assert len(readouts) == len(found), f"{len(readouts)} lts_rd_ready_o pulses for {len(found)} ltf_found"
    for (cyc, got_i, got_q), f in zip(readouts, found):
        lts1 = f[4]
        assert 0 < cyc - f[2] <= 200, f"lts_rd_ready_o came {cyc - f[2]} clocks after ltf_found (expected ~131)"
        exp_i, exp_q = expected_avg(i, q, lts1)
        bad = np.flatnonzero((got_i != exp_i) | (got_q != exp_q))
        if bad.size == 0:
            continue
        # say what kind of wrong it is: a shifted window is the usual one
        hint = ""
        for p in range(-4, 16):
            if lts1 - p < i.size and all(np.array_equal(g, e) for g, e in zip((got_i, got_q), expected_avg(i, q, lts1, p))):
                hint = f". The data matches a window ending at lts1_end - {p}, expected lts1_end - {PUSHBACK}"
        k = int(bad[0])
        raise AssertionError(f"lts1_end={lts1}: {bad.size}/64 averaged samples wrong, first at address {k}: "
                             f"got ({got_i[k]}, {got_q[k]}), expected ({exp_i[k]}, {exp_q[k]}){hint}")


# ------------------------------------------------------------------ tests
@cocotb.test()
async def ltf_clean_test(dut):
    rng = _rng()
    lead, gap = 400, 900
    p0, p1 = packet(rng), packet(rng)
    x = noise(rng, lead + p0.size + gap + p1.size + 500)
    s0, s1 = lead, lead + p0.size + gap
    place(x, s0, p0)
    place(x, s1, p1)
    i, q = quantize(x)
    rd = []
    ev = await run_ltf(dut, i, q, [s0 + FOUND_OFFSET, s1 + FOUND_OFFSET], rng, rd)

    assert not _miss(ev), f"unexpected ltf_miss: {_miss(ev)}"
    f = _found(ev)
    assert len(f) == 2, f"expected 2 ltf_found pulses, got {len(f)}: {f}"
    for (kind, n, cyc, lts0, lts1), s in zip(f, (s0, s1)):
        assert lts1 == s + 319, f"packet at {s}: lts1_end={lts1} (pkt+{lts1 - s}), expected pkt+319"
        assert lts0 == s + 255, f"packet at {s}: lts0_end={lts0} (pkt+{lts0 - s}), expected pkt+255"
        assert lts1 <= n <= lts1 + 8, f"ltf_found came {n - lts1} samples after lts1_end (expected a few)"
    check_avg(rd, f, i, q)


@cocotb.test()
async def ltf_false_peak_test(dut):
    rng = _rng()
    lead = 600
    p = packet(rng)
    x = noise(rng, lead + p.size + 500)
    s = lead
    place(x, s, p)
    # A false peak can only sit in the window before LTS0 if stf_det came early, so pulse it 30
    # samples before the packet: the window (150..300 after stf_det) then spans pkt+120..pkt+270.
    # The lone symbol (2x level, over the STF) ends at pkt+135, 120 samples before the real LTS0.
    det = s - 30
    fake_end = s + 135
    place(x, fake_end - 63, 2 * lone_lts(p))
    i, q = quantize(x)
    above = ref_above(i, q)
    assert above[fake_end - 1:fake_end + 2].any(), "stimulus problem: the lone LTF symbol does not cross the threshold"
    rd = []
    ev = await run_ltf(dut, i, q, [det], rng, rd)

    assert not _miss(ev), f"false peak caused ltf_miss: {_miss(ev)}"
    f = _found(ev)
    assert len(f) == 1, f"expected 1 ltf_found, got {f}"
    _, n, cyc, lts0, lts1 = f[0]
    assert (lts0, lts1) == (s + 255, s + 319), (
        f"lts0/lts1 = pkt+{lts0 - s}/pkt+{lts1 - s}, expected pkt+255/pkt+319 (false peak at pkt+{fake_end - s})")
    check_avg(rd, f, i, q)


@cocotb.test()
async def ltf_no_partner_test(dut):
    rng = _rng()
    lead = 600
    p = packet(rng)                  # only used to set the level of the lone symbol
    x = noise(rng, lead + 900)
    det = lead
    fake_end = det + 200
    place(x, fake_end - 63, lone_lts(p))
    i, q = quantize(x)
    assert ref_above(i, q)[fake_end - 1:fake_end + 2].any(), "stimulus problem: lone LTF symbol below threshold"
    rd = []
    ev = await run_ltf(dut, i, q, [det], rng, rd)

    assert not _found(ev), f"ltf_found without an LTS1 partner: {_found(ev)}"
    assert not rd, "lts_rd_ready_o pulsed without an ltf_found"
    m = _miss(ev)
    assert len(m) == 1, f"expected 1 ltf_miss, got {m}"
    after = m[0][1] - det
    assert SEARCH_MAX <= after <= SEARCH_MAX + 15, f"ltf_miss {after} samples after stf_det, expected ~{SEARCH_MAX}"


@cocotb.test()
async def ltf_multipath_test(dut):
    rng = _rng()
    lead = 400
    p = packet(rng)
    # second path 2 samples late, 90 degrees rotated, 0.87x: splits the peak roughly 0.41 / 0.31
    rx = np.concatenate([p, np.zeros(2)]) + 0.87j * np.concatenate([np.zeros(2), p])
    rx = rx / np.sqrt(1 + 0.87 ** 2)
    x = noise(rng, lead + rx.size + 500)
    s = lead
    place(x, s, rx)
    i, q = quantize(x)
    single, summed = ref_above(i, q, nsum=1), ref_above(i, q)
    for end in (s + 255, s + 319):
        assert not single[end:end + 3].any(), "stimulus problem: a single-sample peak already crosses the threshold"
        assert summed[end:end + 3].any(), "stimulus problem: the 3-sample sum does not cross the threshold"
    rd = []
    ev = await run_ltf(dut, i, q, [s + FOUND_OFFSET], rng, rd)

    assert not _miss(ev), f"multipath packet missed: {_miss(ev)}"
    f = _found(ev)
    assert len(f) == 1, f"expected 1 ltf_found, got {f}"
    _, n, cyc, lts0, lts1 = f[0]
    assert 319 <= lts1 - s <= 321, f"lts1_end = pkt+{lts1 - s}, expected pkt+319..321"
    assert 63 <= lts1 - lts0 <= 65, f"lts1_end - lts0_end = {lts1 - lts0}, expected 64 +/- 1"
    check_avg(rd, f, i, q)


@cocotb.test()
async def ltf_noise_test(dut):
    rng = _rng()
    lead = 600
    x = noise(rng, lead + 1000)
    det = lead
    i, q = quantize(x)
    rd = []
    ev = await run_ltf(dut, i, q, [det, det + 100], rng, rd)     # 2nd pulse lands mid-search: ignored

    assert not _found(ev), f"ltf_found on noise: {_found(ev)}"
    assert not rd, "lts_rd_ready_o pulsed without an ltf_found"
    m = _miss(ev)
    assert len(m) == 1, f"expected exactly 1 ltf_miss (2nd stf_det must be ignored while searching), got {m}"
    after = m[0][1] - det
    assert SEARCH_MAX <= after <= SEARCH_MAX + 15, f"ltf_miss {after} samples after stf_det, expected ~{SEARCH_MAX}"


@cocotb.test()
async def ltf_avg_test(dut):
    rng = _rng()
    p0, p1 = packet(rng), packet(rng)
    p1 = p1 * 30000 / np.max(np.abs(np.r_[p1[160:320].real, p1[160:320].imag]))   # loud: LTF peaks near full scale

    def first_addr(s):                                    # buffer address of the first averaged sample
        return (s + 319 - 127 - PUSHBACK) % 256

    s0 = next(s for s in range(400, 700) if first_addr(s) == 40)                  # 40..167: no wrap
    s1 = next(s for s in range(s0 + p0.size + 600, 9999) if first_addr(s) == 200) # 200..255, 0..71: wraps
    x = noise(rng, s1 + p1.size + 500)
    place(x, s0, p0)
    place(x, s1, p1)
    i, q = quantize(x)
    a = s1 + 319 - 127 - PUSHBACK
    total = np.r_[i[a:a + 64] + i[a + 64:a + 128], q[a:a + 64] + q[a + 64:a + 128]]
    assert total.max() > 32767 and total.min() < -32768, "stimulus problem: the loud packet does not need 17-bit sums"

    rd = []
    ev = await run_ltf(dut, i, q, [s0 + FOUND_OFFSET, s1 + FOUND_OFFSET], rng, rd)
    assert not _miss(ev), f"unexpected ltf_miss: {_miss(ev)}"
    f = _found(ev)
    assert [e[4] for e in f] == [s0 + 319, s1 + 319], f"lts1_end = {[e[4] for e in f]}, expected {[s0 + 319, s1 + 319]}"
    check_avg(rd, f, i, q)
