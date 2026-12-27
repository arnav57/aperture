"""The CSI packet the FPGA sends to the PC: layout, parser and checks. Plain Python, no simulator needed.

Payload, 432 bytes, every field most significant byte first:
    0..3     magic number
    4..7     packet counter: goes up on every fft_done, also for CSIs that were skipped because the sender was busy
    8..9     coarse CFO angle (BAR16, signed)
    10..15   zero
    16..431  52 x {INT32 I, INT32 Q}, subcarriers -26..-1, +1..+26
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

MAGIC = 0x12345678            # MAGIC_NUMBER in tx_ctrl.sv
N_SLOTS = 52
PAYLOAD_BYTES = 16 + 8 * N_SLOTS


def build_payload(counter: int, angle: int, slots: np.ndarray) -> bytes:
    """slots: 52 x 2 integers (I, Q)."""
    head = struct.pack(">IIh6x", MAGIC, counter & 0xFFFFFFFF, ((int(angle) + 0x8000) & 0xFFFF) - 0x8000)
    return head + np.asarray(slots, dtype=np.int64).astype(">i4").tobytes()


def explain_difference(got: bytes, exp: bytes) -> Optional[str]:
    """None if equal, otherwise where and how they differ."""
    if got == exp:
        return None
    if len(got) != len(exp):
        return f"{len(got)} bytes, expected {len(exp)} (tlast on the wrong byte?)"
    n = next(i for i in range(len(exp)) if got[i] != exp[i])
    name = "magic number" if n < 4 else "packet counter" if n < 8 else "CFO angle" if n < 10 else "zero padding" if n < 16 \
        else f"slot {(n - 16) // 8} {'Q' if (n - 16) % 8 >= 4 else 'I'}"
    a = n - n % 8
    msg = f"byte {n} ({name}) is wrong: word {n // 8} is {got[a:a + 8].hex()}, expected {exp[a:a + 8].hex()}"
    if got[:16] == exp[:16]:
        if got[24:] == exp[16:-8]:
            msg += "\n  All CSI slots come out one word late"
        elif got[16:-8] == exp[24:]:
            msg += "\n  All CSI slots come out one word early"
    return msg


def _ones_sum(b: bytes) -> int:
    if len(b) % 2:
        b += b"\0"
    s = sum(struct.unpack(f">{len(b) // 2}H", b))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return s


@dataclass
class UdpFrame:
    dst_mac: str
    src_mac: str
    src_ip: str
    dst_ip: str
    sport: int
    dport: int
    payload: bytes
    errors: List[str]
    cycle: int = 0


@dataclass
class ArpFrame:
    dst_mac: str
    oper: int                 # 1 = request, 2 = reply
    sha: str
    spa: str
    tha: str
    tpa: str
    cycle: int = 0


def _mac(b: bytes) -> str:
    return ":".join(f"{x:02x}" for x in b)


def _ip(b: bytes) -> str:
    return ".".join(str(x) for x in b)


def parse_frame(f: bytes):
    """Ethernet frame without preamble and FCS -> UdpFrame, ArpFrame or None (anything else)."""
    if len(f) < 14:
        return None
    etype = struct.unpack(">H", f[12:14])[0]
    if etype == 0x0806 and len(f) >= 42:
        a = f[14:42]
        return ArpFrame(_mac(f[0:6]), struct.unpack(">H", a[6:8])[0], _mac(a[8:14]), _ip(a[14:18]), _mac(a[18:24]), _ip(a[24:28]))
    if etype != 0x0800 or len(f) < 42 or f[14] != 0x45 or f[23] != 17:
        return None
    ip = f[14:34]
    total = struct.unpack(">H", ip[2:4])[0]
    udp = f[34:14 + total]                                   # short frames are padded, so go by the IP length
    sport, dport, length, csum = struct.unpack(">HHHH", udp[:8])
    err = []
    if _ones_sum(ip) != 0xFFFF:
        err.append("bad IP checksum")
    if length != len(udp):
        err.append(f"UDP length field {length}, but {len(udp)} bytes in the packet")
    if csum and _ones_sum(ip[12:20] + struct.pack(">BBH", 0, 17, length) + udp) != 0xFFFF:
        err.append("bad UDP checksum")
    return UdpFrame(_mac(f[0:6]), _mac(f[6:12]), _ip(ip[12:16]), _ip(ip[16:20]), sport, dport, udp[8:], err)


def check_csi_packets(frames: List[UdpFrame], events, addr: Dict[str, object]) -> Tuple[List[str], Dict[str, object]]:
    """Every csi_done must give exactly one UDP packet, in order, back to the PC that sent the IQ.

    addr: expected dst_mac, src_mac, src_ip, dst_ip, sport, dport. Returns (failures, stats)."""
    ev = sorted(events, key=lambda e: e.cycle)
    done = [e for e in ev if e.source == "csi_done"]
    fails: List[str] = []
    if len(frames) != len(done):
        fails.append(f"csi_udp_count: {len(frames)} CSI packets on the wire for {len(done)} csi_done pulses")
    good, delay = 0, []
    for n, (f, d) in enumerate(zip(frames, done)):
        bad = list(f.errors)
        bad += [f"{k} is {getattr(f, k)}, expected {v}" for k, v in addr.items() if getattr(f, k) != v]
        slots = (d.debug or {}).get("slots")
        cfo = [e.value for e in ev if e.source == "cfo" and e.cycle <= d.cycle]
        if slots is None or not cfo or cfo[-1] is None:
            bad.append("csi_buf or cfo_angle had unknown bits")
        else:
            counter = sum(e.source == "fft_done" and e.cycle <= d.cycle for e in ev)
            iq = np.stack([slots.real, slots.imag], axis=1).astype(np.int64)
            diff = explain_difference(f.payload, build_payload(counter, cfo[-1], iq))
            if diff:
                bad.append(diff)
        if bad:
            fails.append(f"csi_udp packet {n}: " + "; ".join(bad))
        else:
            good += 1
        delay.append(f.cycle - d.cycle)
    return fails, {"sent": len(done), "received": len(frames), "correct": good, "max_delay_cycles": max(delay, default=None)}
