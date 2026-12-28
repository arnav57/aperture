"""IrisEnv: builds the stream, drives iris_top, monitors I_core, scores against truth."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
import cocotb
from cocotb.triggers import Timer

from .checkers import PacketResult
from .coverage import CoverageModel
from .csi_udp import check_csi_packets
from .delivery import Packetizer
from .drivers import ReceivingPc, UdpRgmiiDriver
from .events import DutEvent
from .monitors import (CsiResultMonitor, EdgeEventMonitor, FftResultMonitor, NetMonitor, PulseValueMonitor, SampledTraceMonitor,
                       ValidStreamMonitor)
from .probes import IrisProbes
from .results import ResultWriter
from .scenario import Scenario, ScenarioConfig
from .scoreboard import RunSummary, Scoreboard

ASIC_DV = Path(__file__).resolve().parents[2]
SCENARIO_DIR = ASIC_DV / "iris" / "scenarios"


def load_scenario(name_or_path: str) -> ScenarioConfig:
    """A path to a YAML file, or a name under asic/dv/iris/scenarios/."""
    p = Path(name_or_path)
    if not p.suffix:
        p = SCENARIO_DIR / f"{name_or_path}.yaml"
    if not p.is_file():
        raise FileNotFoundError(f"scenario {name_or_path!r} not found (looked for {p})")
    return ScenarioConfig.from_yaml(p)


class IrisEnv:
    def __init__(self, dut, cfg: ScenarioConfig, seed: int, out_dir: Optional[os.PathLike] = None,
                 max_failure_dumps: int = 20, stray_every: int = 0, pc_arp_first: bool = True, dc: bool = False):
        """stray_every = N: slip one UDP packet that is not for the FPGA in after every N IQ payloads.
        pc_arp_first: the PC asks for the FPGA's MAC before sending (the FPGA learns the PC's MAC from that). False: it does
        not, so the FPGA has to ask by itself before its first CSI packet (as after an FPGA reset with the PC still running)."""
        self.pc_arp_first = pc_arp_first and not dc
        self.dc = dc                    # different cable: IQ goes into ENET1, the CSI must come out of ENET0
        self.dut = dut
        self.stray_every = stray_every
        self.has_tx = hasattr(dut, "I_tx_ctrl")        # CSI sender: check the packets it puts on the wire
        self.udp_stats = None
        self.cfg = cfg
        self.seed = int(seed)
        self.log = logging.getLogger("cocotb.iris.env")
        self.probes = IrisProbes.from_dut(dut)
        self.scenario = Scenario(cfg, self.seed)
        pk = cfg.packetizer
        self.packetizer = Packetizer(int(pk["payload_bytes"]), float(pk["drop_prob"]),
                                     float(pk["odd_prob"]), int(pk["ifg_bytes"]), self.seed)
        self.driver = UdpRgmiiDriver(dut, self.packetizer)
        self.csi_pc = ReceivingPc(dut, self.packetizer) if dc else self.driver      # who gets the CSI
        self.scoreboard = Scoreboard(cfg.checks, ltf=self.probes.ltf_found is not None,
                                     fft=self.probes.fft_done is not None,
                                     csi=self.probes.csi_done is not None)
        self.coverage = CoverageModel(cfg)
        root = Path(out_dir or os.environ.get("APERTURE_RESULTS_DIR") or (Path.cwd() / "results"))
        self.writer = ResultWriter(root / f"{cfg.name}_seed{self.seed}", cfg.name, self.seed)
        self.max_failure_dumps = max_failure_dumps
        self.events: List[DutEvent] = []

    async def _drain(self, expected_samples: int, n_payloads: int):
        # every sample must leave the aligner; allow ~2x the line time of all frames
        timeout_us = 50 + 25 * max(1, n_payloads)
        waited = 0
        while self.iq_mon.count < expected_samples and waited < timeout_us:
            await Timer(1, "us")
            waited += 1
        if self.iq_mon.count < expected_samples:
            self.log.error("drain timeout: %d of %d samples left the aligner", self.iq_mon.count, expected_samples)
        await Timer(5, "us")     # let the STF/CFO/derotator pipelines finish

    async def run(self) -> Tuple[List[PacketResult], RunSummary]:
        from dv.iris.seq import iris_powerup_seq

        stream = self.scenario.build()
        self.log.info("scenario %s seed %d: %d packets, %d samples, noise %.1f dBFS",
                      self.cfg.name, self.seed, len(stream.truths), stream.n_samples, stream.meta["noise_dbfs"])

        await iris_powerup_seq(self.dut, enet0_idle=not self.dc)
        if self.dc:
            self.dut.sw_dc_i.value = 1
            await Timer(1, "us")
            assert int(self.dut.dc_mode_o.value) == 1, "dc_mode_o is still low 1 us after sw_dc_i went high"

        pr = self.probes
        self.iq_mon = ValidStreamMonitor(pr.iq_valid, pr.i, pr.q, pr.clk_period_ps, "aligner").start()
        dbg = self.cfg.debug
        snap = pr.stf_debug if (dbg.get("stf_decision") and pr.stf_debug) else None
        EdgeEventMonitor(pr.stf_det, self.iq_mon, "stf_det", self.events, snapshot=snap).start()
        if pr.stf_raw is not None:     # raw proposal before stf_fsm: debug / diagnostics only
            EdgeEventMonitor(pr.stf_raw, self.iq_mon, "stf_raw", self.events, snapshot=snap).start()
        self.floor_mon = None
        if int(dbg.get("floor_trace_every") or 0) > 0 and pr.floor_debug:
            self.floor_mon = SampledTraceMonitor(pr.iq_valid, pr.floor_debug, self.iq_mon,
                                                 int(dbg["floor_trace_every"])).start()
        if pr.cfo_valid is not None:
            PulseValueMonitor(pr.cfo_valid, pr.cfo_angle, self.iq_mon, "cfo", self.events).start()
        if pr.ltf_found is not None:
            extra = {"lts0_end": pr.lts0_end} if pr.lts0_end is not None else None
            PulseValueMonitor(pr.ltf_found, pr.lts1_end, self.iq_mon, "ltf_found", self.events,
                              signed=False, extra=extra).start()
        if pr.ltf_miss is not None:
            PulseValueMonitor(pr.ltf_miss, None, self.iq_mon, "ltf_miss", self.events).start()
        if pr.fft_done is not None:
            FftResultMonitor(pr.fft_done, pr.fft_mem, self.iq_mon, self.events).start()
        if pr.csi_done is not None:
            CsiResultMonitor(pr.csi_done, pr.csi_mem, self.iq_mon, self.events).start()
        self.derot_mon = None
        if pr.derot_valid is not None:
            self.derot_mon = ValidStreamMonitor(pr.derot_valid, pr.derot_i, pr.derot_q, pr.clk_period_ps, "derot").start()

        self.net_mon = NetMonitor(self.csi_pc.phy.tx, self.iq_mon, on_arp=self.csi_pc.answer_arp).start()
        other_mon = NetMonitor(self.driver.phy.tx, self.iq_mon).start() if self.dc else None
        if self.has_tx and self.pc_arp_first:
            await self.driver.arp_handshake(self.net_mon)

        log = await self.driver.send(stream, stray_every=self.stray_every, seed=self.seed)
        await self._drain(log.delivered_samples, log.payloads_sent)
        if self.has_tx:                # let the last CSI packet leave
            for _ in range(40):
                if len(self.net_mon.udp) >= sum(e.source == "csi_done" for e in self.events):
                    break
                await Timer(1, "us")

        results, summary = self.scoreboard.finalize(
            stream, log, self.events, self.iq_mon.iq(),
            iq_derot=self.derot_mon.iq() if self.derot_mon else None,
            sample_cycles=self.iq_mon.cycles(), scenario=self.cfg.name, seed=self.seed)
        if self.has_tx:
            d, net = self.csi_pc, self.net_mon
            fails, self.udp_stats = check_csi_packets(net.udp, self.events, dict(
                dst_mac=d.SRC_MAC, src_mac=d.DST_MAC, src_ip=d.DST_IP, dst_ip=d.SRC_IP, sport=d.DPORT, dport=d.SPORT))
            asked = [a.tpa for a in net.arp if a.oper == 1]
            if asked and self.pc_arp_first:
                fails.append(f"csi_udp: the FPGA asked for the MAC of {sorted(set(asked))}, but the PC had already introduced itself")
            if not asked and not self.pc_arp_first and self.udp_stats["sent"]:
                fails.append("csi_udp: the FPGA never asked for the PC's MAC address, so where did it send the packets?")
            if other_mon is not None and other_mon.udp:
                fails.append(f"csi_udp: {len(other_mon.udp)} UDP packets came out of ENET1, but different cable mode is on")
            if net.bad or net.other:
                fails.append(f"csi_udp: {len(net.bad)} frames with a bad FCS and {len(net.other)} unknown frames from the FPGA")
            summary.hard_fail.extend(fails)
            summary.meta["csi_udp"] = {**self.udp_stats, "strays_sent": self.driver.strays_sent}
        self.coverage.sample(stream.params, noise_dbfs=stream.meta["noise_dbfs"], log=log, truths=stream.truths)
        out = self.writer.write(results, summary, self.coverage)
        if self.floor_mon is not None and self.floor_mon.rows:
            self.writer.write_trace("floor_trace.csv", self.floor_mon.rows)
        csi = [r for r in results if r.csi is not None]
        if csi:                        # estimate vs truth per packet, for plotting
            np.savez(out / "csi.npz", pkt_id=[r.pkt_id for r in csi], est=[r.csi["est"] for r in csi],
                     true=[r.csi["true"] for r in csi], snr_db=[r.params["snr_db"] for r in csi],
                     csi_snr_db=[r.metrics["csi_snr_db"] for r in csi])
        dumped = 0
        for r in results:
            if (r.hard_fail or r.perf) and dumped < self.max_failure_dumps:
                self.writer.dump_failure(r, stream)
                dumped += 1
        self._report(results, summary, out)
        return results, summary

    def _report(self, results: List[PacketResult], summary: RunSummary, out: Path):
        det = [r for r in results if r.metrics.get("detected")]
        lat = [r.metrics["latency_samples"] for r in det]
        cfo = [r.metrics["cfo_err_hz"] for r in det if r.metrics.get("cfo_err_hz") is not None]
        raw_fa = summary.meta.get("raw_false_alarms")
        ltf = [r for r in results if r.metrics.get("ltf_found") is not None]
        ltf_ok = [r for r in ltf if r.metrics.get("ltf_found")]
        lts_err = [r.metrics["lts1_err"] for r in ltf_ok if r.metrics.get("lts1_err") is not None]
        fft = [r for r in results if r.metrics.get("fft_done_pulses") is not None]
        fft_ok = [r for r in fft if r.metrics["fft_done_pulses"] == 1 and not any(f.startswith("fft_") for f in r.hard_fail)]
        fft_err = [r.metrics["fft_err_max_lsb"] for r in fft_ok if r.metrics.get("fft_err_max_lsb") is not None]
        hw = [r for r in results if r.metrics.get("csi_done_pulses") is not None]
        hw_ok = [r for r in hw if r.metrics["csi_done_pulses"] == 1 and not any(f.startswith("csi_") for f in r.hard_fail)]
        q = [(r.metrics["csi_snr_db"], r.metrics["csi_limit_db"]) for r in fft_ok if r.metrics.get("csi_snr_db") is not None]
        lines = [
            f"packets {summary.n_packets}: PASS {summary.counts['PASS']}, PERF {summary.counts['PERF']}, "
            f"HARD_FAIL {summary.counts['HARD_FAIL']}",
            f"detected {len(det)}/{len(results)}"
            + (f", latency samples min/mean/max {min(lat)}/{np.mean(lat):.1f}/{max(lat)}" if lat else ""),
            (f"CFO error RMS {np.sqrt(np.mean(np.square(cfo))) / 1e3:.2f} kHz, worst {max(map(abs, cfo)) / 1e3:.2f} kHz"
             if cfo else "CFO: no estimates"),
            (f"LTF found {len(ltf_ok)}/{len(ltf)} detected packets"
             + (f", lts1_end error min/max {min(lts_err)}/{max(lts_err)} samples" if lts_err else "")
             if ltf else "LTF: no results"),
            (f"FFT correct {len(fft_ok)}/{len(fft)} packets with an LTF"
             + (f", worst bin error {max(fft_err):.1f} LSB" if fft_err else "") if fft else "FFT: no results"),
            (f"csi_buf correct {len(hw_ok)}/{len(hw)} packets with an FFT" if hw else "csi_buf: no results"),
            (f"CSI vs true channel: SNR min/mean/max {min(a for a, _ in q):.1f}/{np.mean([a for a, _ in q]):.1f}/"
             f"{max(a for a, _ in q):.1f} dB, on average {np.mean([b - a for a, b in q]):.1f} dB below the noise limit"
             if q else "CSI: no estimates"),
            f"false alarms {summary.false_alarms} in {summary.noise_seconds * 1e3:.2f} ms of noise"
            + (f" (raw proposals in noise: {raw_fa})" if raw_fa is not None else "")
            + f"; LTF-confirmed false alarms {summary.meta.get('ltf_false_alarms', 0)}, "
              f"LTF misses in noise {summary.meta.get('ltf_misses_in_noise', 0)}",
            f"results: {out}",
        ]
        if self.udp_stats:
            s = self.udp_stats
            lines.insert(-1, f"CSI packets on the wire: {s['correct']}/{s['sent']} correct"
                         + (f", last byte at most {s['max_delay_cycles']} clocks after csi_done" if s["max_delay_cycles"] is not None else "")
                         + f"; {self.driver.strays_sent} stray UDP packets sent for the FPGA to ignore")
        if summary.hard_fail:
            lines.append("stream hard failures: " + "; ".join(summary.hard_fail))
        for tag, fa_list in (("false alarm", summary.meta.get("false_alarms_detail", [])),
                             ("ignored early rise", summary.meta.get("early_rises_ignored", []))):
            for fa in fa_list[:20]:
                d = fa.get("debug") or {}
                lines.append(
                    f"{tag} @ sample {fa['sample']}: |acf|^2={d.get('acf_abs_sq')} thr={d.get('threshold_r')} "
                    f"acf_shift=({d.get('acf_raw_re_shift')},{d.get('acf_raw_im_shift')}) E_shift={d.get('energy_shift')} "
                    f"energy={d.get('energy_i')} floor={d.get('floor_r')} gate_d2={d.get('above_energy_floor_dNr')} "
                    f"cyc_since_sample={d.get('cycles_since_sample')}")
        for ln in lines:
            self.log.info(ln)
