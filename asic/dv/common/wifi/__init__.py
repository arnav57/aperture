"""Aperture WiFi DVIP: randomized 802.11 stimulus with ground truth, cocotb testbench
components for iris_top, and truth-based checkers.

Stimulus and analysis modules are plain Python (no cocotb import) so they can be unit
tested with pytest; testbench modules (probes, drivers, monitors, env) need cocotb.
"""
from .truth import (FS, CFO_WRAP_HZ, Field, PacketTruth, StfWindows, bar16_to_hz,
                    cfo_to_bar16, wrap16)
from .phy import NonHtTx, TxPacket
from .scenario import PacketParams, Range, Scenario, ScenarioConfig, Stream
