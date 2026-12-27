"""Event-driven monitors for iris_top internals (cocotb 2.x).

They wake on edges of the signals they watch rather than on every dp_clk edge, which keeps
long multi-packet sims fast. Assumption (true for the current RTL): iq_valid and
iq_derot_valid are single-cycle pulses, never high on two consecutive cycles, so one
rising edge = one sample.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import cocotb
from cocotb.triggers import Edge, ReadOnly, RisingEdge

from .csi_udp import ArpFrame, UdpFrame, parse_frame
from .events import DutEvent

try:
    from cocotb.utils import get_sim_time
except ImportError:  # pragma: no cover
    from cocotb.simtime import get_sim_time  # type: ignore


def _now_ps() -> float:
    try:
        return float(get_sim_time(unit="ps"))
    except TypeError:  # older cocotb
        return float(get_sim_time(units="ps"))


def _bit(sig) -> Optional[int]:
    try:
        return int(sig.value)
    except (ValueError, TypeError):
        return None


def _read(sig) -> Optional[int]:
    """Signed value for multi-bit signals, plain int for 1-bit; None if X/Z."""
    v = sig.value
    try:
        width = len(v)
    except TypeError:          # scalar Logic
        width = 1
    try:
        if width <= 8:         # flags / short delay lines (e.g. above_energy_floor_dNr): unsigned bits
            return int(v)
        return int(v.to_signed()) if hasattr(v, "to_signed") else int(v.signed_integer)
    except (ValueError, TypeError, AttributeError):
        return None


def _signed(sig) -> int:
    v = sig.value
    try:
        return int(v.to_signed())
    except AttributeError:
        return int(v.signed_integer)


class _Task:
    def start(self):
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        t = getattr(self, "_task", None)
        if t is not None:
            t.cancel()

    async def _run(self):  # pragma: no cover
        raise NotImplementedError


class ValidStreamMonitor(_Task):
    """Captures (I, Q) on every valid pulse and the dp_clk cycle it arrived on.

    The aligner-output instance doubles as the SampleCounter: its count is the DUT sample
    index used to time every other event.
    """

    def __init__(self, valid, i, q, clk_period_ps: float, name: str = "iq"):
        self.valid, self.i, self.q = valid, i, q
        self.period = clk_period_ps
        self.name = name
        self._i: List[int] = []
        self._q: List[int] = []
        self._cyc: List[int] = []

    @property
    def count(self) -> int:
        return len(self._i)

    def cycle_now(self) -> int:
        return int(round(_now_ps() / self.period))

    async def _run(self):
        while True:
            await RisingEdge(self.valid)
            await ReadOnly()
            self._i.append(_signed(self.i))
            self._q.append(_signed(self.q))
            self._cyc.append(self.cycle_now())

    def iq(self) -> np.ndarray:
        return np.stack([np.array(self._i, dtype=np.int16), np.array(self._q, dtype=np.int16)], axis=1) \
            if self._i else np.zeros((0, 2), dtype=np.int16)

    def cycles(self) -> np.ndarray:
        return np.array(self._cyc, dtype=np.int64)


SampleCounter = ValidStreamMonitor


class EdgeEventMonitor(_Task):
    """Rise/fall of a 1-bit signal -> DutEvent stamped with the current sample index.

    snapshot: optional {name: handle}; on a rise their values are read (ReadOnly phase of the
    same edge) into DutEvent.debug. For stf_det this is the cycle after the decision register
    loaded; acf/energy only change once per sample (~5 cycles), so these are almost always the
    values that made the decision. 'cycles_since_sample' says how far the rise is from the last
    aligner sample.
    """

    def __init__(self, signal, counter: ValidStreamMonitor, source: str, events: List[DutEvent],
                 snapshot: Optional[Dict[str, object]] = None):
        self.signal, self.counter, self.source, self.events = signal, counter, source, events
        self.snapshot = snapshot

    async def _run(self):
        while True:
            await (self.signal.value_change if hasattr(self.signal, "value_change") else Edge(self.signal))
            await ReadOnly()
            v = _bit(self.signal)
            if v is None:
                continue
            cyc = self.counter.cycle_now()
            dbg = None
            if v and self.snapshot:
                dbg = {k: _read(h) for k, h in self.snapshot.items()}
                last = self.counter._cyc[-1] if self.counter._cyc else None
                dbg["cycles_since_sample"] = None if last is None else cyc - last
            self.events.append(DutEvent(self.source, "rise" if v else "fall",
                                        self.counter.count - 1, cyc, debug=dbg))


class PulseValueMonitor(_Task):
    """Valid pulse + value bus -> DutEvent(kind='pulse', value=...).

    value may be None (pulse only). signed=False reads the bus as unsigned (e.g. a sample index).
    extra: optional {name: handle} read on the same edge into DutEvent.debug (unsigned).
    """

    def __init__(self, valid, value, counter: ValidStreamMonitor, source: str, events: List[DutEvent],
                 signed: bool = True, extra: Optional[Dict[str, object]] = None):
        self.valid, self.value, self.counter, self.source, self.events = valid, value, counter, source, events
        self.signed, self.extra = signed, extra

    def _val(self) -> Optional[int]:
        if self.value is None:
            return None
        try:
            return _signed(self.value) if self.signed else int(self.value.value)
        except (ValueError, TypeError):
            return None

    async def _run(self):
        while True:
            await RisingEdge(self.valid)
            await ReadOnly()
            dbg = None
            if self.extra:
                dbg = {}
                for k, h in self.extra.items():
                    try:
                        dbg[k] = int(h.value)
                    except (ValueError, TypeError):
                        dbg[k] = None
            self.events.append(DutEvent(self.source, "pulse", self.counter.count - 1,
                                        self.counter.cycle_now(), self._val(), debug=dbg))


class FftResultMonitor(_Task):
    """On every fft_done pulse, reads the 64 bins straight out of fft_buf (no simulated time used).
    DutEvent.debug["bins"] = 64 complex values, or None if any bit was X/Z."""

    def __init__(self, done, mem, counter: ValidStreamMonitor, events: List[DutEvent]):
        self.done, self.mem, self.counter, self.events = done, mem, counter, events

    @staticmethod
    def _unpack(word: int) -> complex:
        i, q = word >> 18, word & 0x3FFFF            # {INT18 I, INT18 Q}
        return complex(i - (1 << 18) if i >> 17 else i, q - (1 << 18) if q >> 17 else q)

    async def _run(self):
        while True:
            await RisingEdge(self.done)
            await ReadOnly()
            try:
                bins = np.array([self._unpack(int(self.mem[k].value)) for k in range(64)])
            except (ValueError, TypeError):
                bins = None
            self.events.append(DutEvent("fft_done", "pulse", self.counter.count - 1,
                                        self.counter.cycle_now(), debug={"bins": bins}))


class CsiResultMonitor(_Task):
    """On every csi_done pulse, reads the 52 slots out of csi_buf. DutEvent.debug["slots"] = 52 complex
    values ({INT32 I, INT32 Q}), or None if any bit was X/Z."""

    def __init__(self, done, mem, counter: ValidStreamMonitor, events: List[DutEvent]):
        self.done, self.mem, self.counter, self.events = done, mem, counter, events

    @staticmethod
    def _unpack(word: int) -> complex:
        i, q = word >> 32, word & 0xFFFFFFFF
        return complex(i - (1 << 32) if i >> 31 else i, q - (1 << 32) if q >> 31 else q)

    async def _run(self):
        while True:
            await RisingEdge(self.done)
            await ReadOnly()
            try:
                slots = np.array([self._unpack(int(self.mem[n].value)) for n in range(52)])
            except (ValueError, TypeError):
                slots = None
            self.events.append(DutEvent("csi_done", "pulse", self.counter.count - 1,
                                        self.counter.cycle_now(), debug={"slots": slots}))


class NetMonitor(_Task):
    """Everything the FPGA sends out of its Ethernet pins, sorted into .udp / .arp / .other (raw bytes).
    sink: cocotbext-eth RgmiiSink. Frames with a bad FCS go to .bad. on_arp: coroutine function called with every ArpFrame."""

    def __init__(self, sink, counter: ValidStreamMonitor, on_arp=None):
        self.sink, self.counter, self.on_arp = sink, counter, on_arp
        self.udp: List[UdpFrame] = []
        self.arp: List[ArpFrame] = []
        self.other: List[bytes] = []
        self.bad: List[bytes] = []

    async def _run(self):
        while True:
            frame = await self.sink.recv()
            data = bytes(frame.get_payload())
            if not frame.check_fcs():
                self.bad.append(data)
                continue
            f = parse_frame(data)
            if f is None:
                self.other.append(data)
                continue
            f.cycle = self.counter.cycle_now()
            (self.udp if isinstance(f, UdpFrame) else self.arp).append(f)
            if self.on_arp is not None and isinstance(f, ArpFrame):
                cocotb.start_soon(self.on_arp(f))


class SampledTraceMonitor(_Task):
    """Every `every`-th aligner sample, record {name: value} (e.g. energy_i vs floor_r)."""

    def __init__(self, valid, signals: Dict[str, object], counter: ValidStreamMonitor, every: int = 64):
        self.valid, self.signals, self.counter, self.every = valid, signals, counter, max(1, int(every))
        self.rows: List[Dict[str, Optional[int]]] = []

    async def _run(self):
        n = 0
        while True:
            await RisingEdge(self.valid)
            await ReadOnly()
            n += 1
            if n % self.every == 0:
                row = {"sample": self.counter.count - 1, "cycle": self.counter.cycle_now()}
                row.update({k: _read(h) for k, h in self.signals.items()})
                self.rows.append(row)
