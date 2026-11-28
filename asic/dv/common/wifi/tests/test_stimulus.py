import numpy as np
import pytest

from dv.common.wifi.channel import Multipath
from dv.common.wifi.phy import NonHtTx, PILOT_POLARITY
from dv.common.wifi.scenario import Range, Scenario, ScenarioConfig, PacketParams
from dv.common.wifi.truth import (CFO_WRAP_HZ, FS, PacketTruth, bar16_to_hz, cfo_to_bar16, wrap16)

from conftest import ASIC

WIFI_BIN = ASIC / "scripts" / "wifi" / "wifi_iq.bin"


def ncorr(a, b):
    return np.abs(np.vdot(a, b)) / (np.linalg.norm(a) * np.linalg.norm(b))


# ------------------------------------------------------------------ PHY
def test_stf_is_16_periodic_and_unit_power():
    stf = NonHtTx.stf()
    assert stf.size == 160
    assert np.allclose(stf[16:], stf[:-16])
    assert np.isclose(np.mean(np.abs(stf) ** 2), 1.0, rtol=1e-6)


def test_ltf_structure():
    ltf = NonHtTx.ltf()
    sym = NonHtTx.ltf_symbol()
    assert ltf.size == 160
    assert np.allclose(ltf[32:96], sym) and np.allclose(ltf[96:], sym)
    assert np.allclose(ltf[:32], sym[32:])
    assert np.isclose(np.mean(np.abs(sym) ** 2), 1.0, rtol=1e-6)


def test_pilot_polarity_starts_like_the_standard():
    # 802.11-2020 Eq. 17-25 begins 1,1,1,1,-1,-1,-1,1,-1,-1,-1,-1,1,1,-1,1
    assert list(PILOT_POLARITY[:16]) == [1, 1, 1, 1, -1, -1, -1, 1, -1, -1, -1, -1, 1, 1, -1, 1]


def test_packet_field_layout():
    pkt = NonHtTx().packet(3, np.random.default_rng(0))
    f = pkt.fields
    assert f["STF"] == (0, 160) and f["LTF_GI"] == (160, 32)
    assert f["LTF1"] == (192, 64) and f["LTF2"] == (256, 64)
    assert f["SIG"] == (320, 80) and f["DATA0"] == (400, 80) and f["DATA2"] == (560, 80)
    assert pkt.length == 640


@pytest.mark.skipif(not WIFI_BIN.exists(), reason="gen.m output not present")
def test_matches_matlab_gen_m_preamble():
    """gen.m: 5000 noise samples, then a non-HT packet at 20 dB SNR. Our STF/LTF must line up."""
    raw = np.fromfile(WIFI_BIN, dtype=">i2").astype(float)
    rx = raw[0::2] + 1j * raw[1::2]
    stf, ltf = NonHtTx.stf(), NonHtTx.ltf()
    best = max(range(4990, 5011), key=lambda s: ncorr(stf, rx[s:s + 160]))
    assert best == 5000
    # skip the first/last couple of samples, MATLAB windows the field edges
    assert ncorr(stf[2:-2], rx[best + 2:best + 158]) > 0.97
    assert ncorr(ltf[2:-2], rx[best + 162:best + 318]) > 0.97


# ------------------------------------------------------------------ truth
@pytest.mark.parametrize("f_hz", [0.0, 50e3, -50e3, 96e3, -96e3, 300e3, 620e3])
def test_cfo_angle_matches_acf_of_a_rotated_stf(f_hz):
    """The truth angle equals the angle of sum x[n] conj(x[n-16]) for a clean rotated STF."""
    stf = NonHtTx.stf()
    n = np.arange(stf.size)
    x = stf * np.exp(2j * np.pi * f_hz * n / FS)
    acf = np.sum(x[16:] * np.conj(x[:-16]))
    lsb = np.angle(acf) / (2 * np.pi) * 65536
    assert abs(wrap16(round(lsb) - cfo_to_bar16(f_hz))) <= 1


def test_bar16_scale_and_wrap():
    assert cfo_to_bar16(96e3) == 5033
    assert abs(bar16_to_hz(1) - 19.073) < 1e-3
    assert CFO_WRAP_HZ == 625e3
    # +650 kHz aliases to about -600 kHz
    assert abs(bar16_to_hz(cfo_to_bar16(650e3)) - (650e3 - 1.25e6)) < 20


def test_windows_flat_channel():
    t = PacketTruth(0, 0, stf_start=1000, stf_len=160, cfo_hz=0, snr_db=20, channel="A", n_data_symbols=0)
    t.fields = {k: __import__("dv.common.wifi.truth", fromlist=["Field"]).Field(k, 1000 + o, l)
                for k, (o, l) in NonHtTx().packet(0, np.random.default_rng(0)).fields.items()}
    w = t.windows()
    assert w.plateau == (1031, 1159)
    assert w.rise_deadline == 1087
    assert w.rise_earliest == 1016
    assert w.miss_after == 1256


# ------------------------------------------------------------------ channel
def test_multipath_flat_and_dispersive():
    mp = Multipath()
    d, g = mp.taps("A", np.random.default_rng(0))
    assert list(d) == [0.0] and g[0] == 1
    d, g = mp.taps("D", np.random.default_rng(0))
    assert np.isclose(np.sum(np.abs(g) ** 2), 1.0)
    assert d.max() == pytest.approx(250.0)


def test_multipath_records_truth_and_keeps_first_tap_aligned():
    cfg = ScenarioConfig(packets=1, channels=["custom"], snr_db=Range(30, 30),
                         reflectors=[(0, 0, 0), (100, -6, 90)], noise_dbfs=Range(-50, -50))
    s = Scenario(cfg, 3).build()
    t = s.truths[0]
    assert t.channel_span == 2           # 100 ns = 2 samples
    assert t.stf_len == 158
    assert len(t.H) == 52 and len(t.taps) == 2
    # after the channel span the received STF is 16-periodic again (that is the plateau)
    rx = s.complex()
    a = t.stf_start + t.channel_span
    assert ncorr(rx[a + 16:t.stf_start + 160], rx[a:t.stf_start + 144]) > 0.98
    assert s.meta["clipped_samples"] == 0


# ------------------------------------------------------------------ scenario
def test_stream_is_reproducible_and_truth_is_consistent():
    cfg = ScenarioConfig(packets=5, channels=["A", "C", "E"], cfo_hz=Range(-96e3, 96e3),
                         snr_db=Range(0, 30), gap_samples=Range(500, 2000))
    a, b = Scenario(cfg, 11).build(), Scenario(cfg, 11).build()
    assert np.array_equal(a.iq, b.iq)
    assert a.iq.dtype == np.int16
    starts = [t.stf_start for t in a.truths]
    assert starts == sorted(starts) and starts[0] == cfg.lead_samples
    for t, p in zip(a.truths, a.params):
        assert t.cfo_hz == p.cfo_hz and t.snr_db == p.snr_db
    # noise regions never overlap a packet
    for lo, hi in a.noise_regions:
        for t in a.truths:
            assert hi <= t.start or lo >= t.end
    assert len(a.to_bytes()) == 4 * a.n_samples


def test_snr_scaling():
    cfg = ScenarioConfig(packets=1, snr_db=Range(10, 10), noise_dbfs=Range(-40, -40), n_data_symbols=Range(20, 20))
    s = Scenario(cfg, 1).build()
    t = s.truths[0]
    x = s.complex()
    p_pkt = np.mean(np.abs(x[t.start:t.end]) ** 2)
    p_noise = np.mean(np.abs(x[:t.start - 10]) ** 2)
    assert 10 * np.log10(p_pkt / p_noise - 1) == pytest.approx(10, abs=0.5)


def test_grid_mode_enumerates_cells():
    cfg = ScenarioConfig.from_dict({"packets": 2, "grid": True, "snr_db": {"values": [0, 10]},
                                    "cfo_hz": {"values": [0, 5e4, 1e5]}, "channels": ["A", "B"]})
    ps = list(Scenario(cfg, 0).draw())
    assert len(ps) == 2 * 3 * 2 * 2
    assert {(p.snr_db, p.cfo_hz, p.channel) for p in ps} == {
        (s, c, ch) for s in (0, 10) for c in (0, 5e4, 1e5) for ch in ("A", "B")}


def test_negative_gap_marks_overlap():
    cfg = ScenarioConfig(packets=2, gap_samples=Range(-300, -300), n_data_symbols=Range(4, 4))
    s = Scenario(cfg, 0).build()
    assert all(t.overlapped for t in s.truths)


def test_yaml_unknown_key_rejected():
    with pytest.raises(ValueError):
        ScenarioConfig.from_dict({"pakets": 3})
