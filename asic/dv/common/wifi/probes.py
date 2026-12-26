"""Signal handles for iris_top. The only place that knows hierarchy and signal names."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

DP_CLK_PERIOD_PS = 1e6 / 125.0      # 125 MHz datapath clock from the PLL (iris_pll c2)


def _opt(scope, name: str) -> Optional[Any]:
    try:
        return getattr(scope, name)
    except AttributeError:
        return None


@dataclass
class IrisProbes:
    # top-level pins (drive side)
    refclk: Any
    rstn: Any
    pll_lock: Any
    # observation points under dut.I_core
    clk: Any
    iq_valid: Any
    i: Any
    q: Any
    stf_det: Any                       # qualified detection (stf_fsm STF_FOUND pulse)
    cfo_valid: Optional[Any]
    cfo_angle: Optional[Any]
    derot_valid: Optional[Any]
    derot_i: Optional[Any]
    derot_q: Optional[Any]
    stf_raw: Optional[Any] = None      # raw single-threshold proposal from stf_decision
    stf_state: Optional[Any] = None    # stf_fsm state register
    stf_debug: Optional[Dict[str, Any]] = None   # stf_decision internals, snapshotted on each stf_det rise
    floor_debug: Optional[Dict[str, Any]] = None # energy vs noise floor, traced every N samples
    ltf_found: Optional[Any] = None    # ltf_samp: LTS0/LTS1 pair found (1-cycle pulse)
    ltf_miss: Optional[Any] = None     # ltf_samp: no LTF after stf_det (1-cycle pulse)
    lts0_end: Optional[Any] = None     # 16-bit sample index of the LTS0 peak (valid with ltf_found)
    lts1_end: Optional[Any] = None     # 16-bit sample index of the LTS1 peak (valid with ltf_found)
    fft_done: Optional[Any] = None     # fft: transform finished (1-cycle pulse)
    fft_mem: Optional[Any] = None      # fft_buf memory: bin k at address k once fft_done has pulsed
    csi_done: Optional[Any] = None     # csi: channel estimate stored (1-cycle pulse)
    csi_mem: Optional[Any] = None      # csi_buf memory: subcarriers -26..-1, +1..+26 in slots 0..51
    clk_period_ps: float = DP_CLK_PERIOD_PS

    @classmethod
    def from_dut(cls, dut) -> "IrisProbes":
        """dut is iris_top."""
        core = dut.I_core
        cfo = _opt(core, "cfo_coarse")
        dec = _opt(_opt(core, "I_stf_det"), "I_stf_decision") if _opt(core, "I_stf_det") is not None else None
        stf_debug = floor_debug = None
        fsm = _opt(_opt(core, "I_stf_det"), "I_stf_fsm") if _opt(core, "I_stf_det") is not None else None
        if dec is not None:
            names = ["acf_abs_sq", "threshold_r", "energy_sq_r", "acf_raw_re_shift", "acf_raw_im_shift",
                     "energy_shift", "energy_i", "floor_r", "acf_above_threshold", "above_energy_floor",
                     "above_energy_floor_dNr", "acf_above_threshold_r"]
            stf_debug = {n: h for n in names if (h := _opt(dec, n)) is not None}
            if fsm is not None:
                for n in ("stf_st_r", "stf_cnt_r"):
                    if (h := _opt(fsm, n)) is not None:
                        stf_debug[f"fsm_{n}"] = h
            floor_debug = {n: h for n in ("energy_i", "floor_r", "energy_shift") if (h := _opt(dec, n)) is not None}
        fft = _opt(core, "I_fft")
        fft_buf = _opt(fft, "I_fft_buf") if fft is not None else None
        fft_mem = _opt(fft_buf, "mem_r") if fft_buf is not None else None
        # a renamed signal must not silently switch the LTF index / FFT / CSI checks off
        if _opt(core, "ltf_found") is not None and _opt(core, "lts1_end") is None:
            raise AttributeError("iris_core has ltf_found but no lts1_end: update dv/common/wifi/probes.py")
        csi = _opt(core, "I_csi")
        csi_buf = _opt(csi, "I_csi_buf") if csi is not None else None
        csi_mem = _opt(csi_buf, "mem_r") if csi_buf is not None else None
        return cls(
            refclk=dut.refclk_i, rstn=dut.rstn_i, pll_lock=dut.pll_lock_o,
            clk=core.clk_i, iq_valid=core.iq_valid, i=core.i, q=core.q,
            stf_det=core.stf_det,
            stf_raw=_opt(dec, "stf_det_r") if dec is not None else None,
            stf_state=_opt(fsm, "stf_st_r") if fsm is not None else None,
            cfo_valid=_opt(cfo, "cfo_valid") if cfo is not None else None,
            cfo_angle=_opt(cfo, "cfo_angle") if cfo is not None else None,
            derot_valid=_opt(core, "iq_derot_valid"),
            derot_i=_opt(core, "i_derot"),
            derot_q=_opt(core, "q_derot"),
            stf_debug=stf_debug or None,
            floor_debug=floor_debug or None,
            ltf_found=_opt(core, "ltf_found"),
            ltf_miss=_opt(core, "ltf_miss"),
            lts0_end=_opt(core, "lts0_end"),
            lts1_end=_opt(core, "lts1_end"),
            fft_done=_opt(core, "fft_done") if fft_mem is not None else None,
            fft_mem=fft_mem,
            csi_done=_opt(core, "csi_done") if csi_mem is not None else None,
            csi_mem=csi_mem,
        )
