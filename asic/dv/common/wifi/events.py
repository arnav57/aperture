"""DUT events as seen by the monitors (plain data, no cocotb)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class DutEvent:
    source: str                 # 'stf_det' | 'cfo' | ...
    kind: str                   # 'rise' | 'fall' | 'pulse'
    sample: int                 # DUT sample index (aligner iq_valid count - 1 at the event)
    cycle: int                  # dp_clk cycle at the event
    value: Optional[int] = None # e.g. cfo_angle_o for a 'pulse'
    debug: Optional[Dict[str, Any]] = None  # internal snapshot taken with the event (see probes.stf_debug)
