# Aperture WiFi DVIP

Randomized 802.11 (non-HT, 20 MSPS) stimulus with ground truth, driven into `iris_top`
over the ENET1 RGMII pins, with checkers that grade `I_core` against that truth:
when the STF starts, how long it lasts, and the true CFO angle (BAR16).

## Layout

| Layer | Modules | Needs cocotb |
| --- | --- | --- |
| Stimulus | `scenario.py` (ScenarioConfig, Scenario, Stream), `phy.py` (NonHtTx), `channel.py` (impairments), `truth.py` (PacketTruth, BAR16 helpers) | no |
| Delivery | `delivery.py` (Packetizer, DeliveryLog: UDP chunking, drops, junk bytes) | no |
| Testbench | `probes.py` (IrisProbes), `drivers.py` (UdpRgmiiDriver), `monitors.py`, `env.py` (IrisEnv) | yes |
| Analysis | `events.py`, `checkers.py`, `scoreboard.py`, `coverage.py`, `results.py` | no |

## Running

```bash
# unit tests for the pure-Python parts (no simulator, no Questa seat)
cd asic/dv/common/wifi && python -m pytest -q tests

# one sim (from asic/scripts, conda shell)
python run.py -tb iris -top iris_top -test iris_rand_test --scenario smoke --seed 1
python run.py -tb iris -top iris_top -test iris_stf_det_test          # directed clean-packet checks

# a regression list (serial, --no-waves), then the HTML report
python regress.py nightly
python report.py ../regress/nightly_<timestamp>
```

Scenarios live in `asic/dv/iris/scenarios/*.yaml`, regression lists in
`asic/dv/iris/regressions/*.yaml`. Each sim writes `results.jsonl` (one line per packet),
`summary.json` (counts, false alarms, coverage holes) and `failures/pkt_NNNN/`
(samples, truth, replay command) under `<sim folder>/results/` or `--results-dir`.

## Pass/fail

Hard failures fail the test: aligner sample mismatch or count, `stf_det` chatter, zero or
several `cfo_valid` pulses for one detection (softened to perf flags for overlapped packets
or packets hit by a dropped UDP payload). Everything else (missed, late, CFO error over
`checks.cfo_err_hz_max`, derotation residual) is a perf flag judged per bin in the report.

## Notes

- Multipath A-F uses exponential PDPs with the TGn RMS delay spreads; not the TGn tap tables.
- SIG and DATA carry random symbols (exact STF/LTF), enough for STF/CFO/derotation checks.
- Monitors are edge-driven: they assume `iq_valid` and `iq_derot_valid` are single-cycle pulses.
