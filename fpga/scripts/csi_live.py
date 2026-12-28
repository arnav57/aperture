"""Live view: a constant stream of WiFi packets goes to the FPGA, and the CSI that comes back is drawn as it arrives.

    python csi_live.py --dc               different cable (DCT): SW[1] up, CSI comes back on the cable in ENET0
    python csi_live.py                    same cable (SCT): both switches down
    python csi_live.py --dc --rate 1000   1000 WiFi packets per second (default 100)
    python csi_live.py --dc --rate 0      as fast as this PC can send
    python csi_live.py --dc --seconds 30  stops by itself, otherwise Ctrl+C

The scene: the direct path from TX to RX, plus one reflection (think of a person) that walks closer and further away.
Where the two paths cancel, the CSI has a dip, and the dips move as the reflection moves. The CFO drifts along too.
It is in slow motion: at a real walking speed the dips would sweep too fast to see.

    top       size of the CSI per subcarrier: bars = measured by the FPGA, yellow = the true channel
    bottom    the same over time, newest line on top, dark = dip

One scene is 10 seconds, made by the simulation's generator before it starts, and then repeats.
"""
import argparse
import os
import shutil
import sys
import threading
import time

import numpy as np

from csi_test import (DC_FPGA, DC_PC, PAYLOAD_BYTES, Range, Scenario, ScenarioConfig, USED_K, csi_quality, open_dc_socket,
                      open_socket, parse_csi)
from dv.common.wifi.truth import bar16_to_hz

SCENE_FPS, SCENE_S = 60, 10                 # the reflection moves 60 times per second
SAMPLES = 4 * 368                           # per WiFi packet: exactly 4 full UDP packets
LEAD = 300                                  # noise before the packet
DRAW_FPS = 15
HISTORY_S = 0.4                             # time between two lines of the lower picture
FULL = 1.6                                  # top of the bars, relative to the average size
RAMP = np.array([[10, 8, 40], [60, 20, 110], [150, 40, 120], [225, 90, 70], [250, 180, 60], [255, 250, 190]], float)


def make_scene(snr_db, seed):
    """One WiFi packet per scene step: returns [(4 UDP payloads, truth, extra path in metres)]."""
    n, scene = SCENE_FPS * SCENE_S, []
    for i in range(n):
        turn = 2 * np.pi * i / n
        metres = 17 - 11 * np.cos(turn)                              # 6 m to 28 m longer than the direct path, and back
        phase = -(360 * 6 * (1 - np.cos(turn)) / 2)                  # whole turns, so that the scene repeats without a jump
        cfo = 60e3 * np.sin(turn)
        cfg = ScenarioConfig(name="live", packets=1, channels=["custom"], reflectors=[(0.0, 0.0, 0.0), (metres / 0.2998, -4.0, phase)],
                             snr_db=Range(snr_db, snr_db), cfo_hz=Range(cfo, cfo), n_data_symbols=Range(1, 1), lead_samples=LEAD)
        stream = Scenario(cfg, seed * 10000 + i).build()
        raw = stream.to_bytes()[:SAMPLES * 4]
        scene.append(([raw[k:k + 1472] for k in range(0, len(raw), 1472)], stream.truths[0], metres))
    return scene


class Sender(threading.Thread):
    def __init__(self, sock, fpga, scene, rate):
        super().__init__(daemon=True)
        self.sock, self.fpga, self.scene, self.rate = sock, fpga, scene, rate
        self.log, self.running = [], True                            # log: scene step of every packet sent

    def run(self):
        start = time.perf_counter()
        while self.running:
            t = time.perf_counter() - start
            if self.rate and len(self.log) >= t * self.rate:
                time.sleep(0.001)
                continue
            step = int(t * SCENE_FPS) % len(self.scene)
            self.log.append(step)
            for payload in self.scene[step][0]:
                self.sock.sendto(payload, self.fpga)


class LiveReceiver(threading.Thread):
    """Counts everything, keeps only the newest CSI packet: drawing must never slow the receiving down."""

    def __init__(self, sock, source):
        super().__init__(daemon=True)
        self.sock, self.source, self.running = sock, source, True
        self.count = self.bad = 0
        self.first = self.newest = None                              # packet counters
        self.data, self.last = None, time.perf_counter()

    def run(self):
        self.sock.settimeout(0.1)
        while self.running:
            try:
                data, addr = self.sock.recvfrom(4096)
            except OSError:                                          # timeout, or Windows reporting "port unreachable"
                continue
            if addr != self.source:
                continue
            if len(data) != PAYLOAD_BYTES:
                self.bad += 1
                continue
            counter = int.from_bytes(data[4:8], "big")
            if self.first is None:
                self.first = counter
            self.count, self.newest, self.data, self.last = self.count + 1, counter, data, time.perf_counter()


def color(v):
    """Size relative to FULL (0..1) -> RGB."""
    x = min(max(v, 0.0), 1.0) * (len(RAMP) - 1)
    i = min(int(x), len(RAMP) - 2)
    return tuple(int(c) for c in RAMP[i] + (RAMP[i + 1] - RAMP[i]) * (x - i))


def with_gap(values):
    """52 subcarriers -> 53 columns, None where the unused subcarrier 0 is."""
    return list(values[:26]) + [None] + list(values[26:])


def draw_bars(size, true, rows, w):
    out = []
    size, true = with_gap(size / FULL * rows), with_gap(true / FULL * rows)
    for r in range(rows - 1, -1, -1):
        rgb = color((r + 0.5) / rows)
        line = "       "
        for s, t in zip(size, true):
            if s is None:
                line += " " * w
                continue
            fill = min(max(s - r, 0.0), 1.0)
            if min(int(t), rows - 1) == r:
                back = "\x1b[48;2;%d;%d;%dm" % rgb if fill > 0.5 else ""
                line += f"{back}\x1b[38;2;255;230;0m" + "━" * w + "\x1b[0m"
            else:
                line += "\x1b[38;2;%d;%d;%dm" % rgb + " ▁▂▃▄▅▆▇█"[int(fill * 8)] * w + "\x1b[0m"
        out.append(line)
    return out


def draw_history(size, w):
    return "".join(" " * w if v is None else "\x1b[48;2;%d;%d;%dm" % color(v / FULL) + " " * w for v in with_gap(size)) + "\x1b[0m"


def axis(w):
    line = [" "] * (53 * w + 4)
    for k in (-26, -13, 0, 13, 26):
        text, at = f"{k:+d}" if k else "0", (k + 26) * w
        line[at:at + len(text)] = text
    return "       " + "".join(line).rstrip()


def main():
    ap = argparse.ArgumentParser(description="Stream WiFi packets to the FPGA and draw the CSI live.")
    ap.add_argument("--dc", action="store_true", help="different cable: the CSI comes back on the cable in ENET0")
    ap.add_argument("--rate", type=float, default=100, help="WiFi packets per second, 0 = as fast as possible (default 100)")
    ap.add_argument("--seconds", type=float, default=0, help="stop after this long (default: Ctrl+C)")
    ap.add_argument("--snr", type=float, default=30, help="signal to noise ratio in dB (default 30)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--fpga-ip", default="192.168.1.128")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    os.system("")                                                    # switches on colors in cmd

    fpga = (a.fpga_ip, 6000)
    sock, _ = open_socket(fpga, 5000)
    rx_sock = open_dc_socket() if a.dc else sock
    print("making the scene ...", flush=True)
    scene = make_scene(a.snr, a.seed)

    rx = LiveReceiver(rx_sock, DC_FPGA if a.dc else fpga)
    tx = Sender(sock, fpga, scene, a.rate)
    rx.start()
    tx.start()
    mode = f"DCT   PC -> ENET1 -> DSP -> ENET0 -> PC ({DC_PC[0]})" if a.dc else "SCT   PC -> ENET1 -> DSP -> ENET1 -> PC"
    start, history, missed, qualities = time.perf_counter(), [], 0, []
    next_line = start
    speeds = [(start, 0)]
    print("\x1b[?1049h\x1b[?25l", end="")                            # own screen, no cursor
    try:
        while not a.seconds or time.perf_counter() - start < a.seconds:
            time.sleep(1 / DRAW_FPS)
            now, data, sent, back = time.perf_counter(), rx.data, len(tx.log), rx.count
            if data is None:
                if now - start > 3:
                    break
                continue
            csi = parse_csi(data)
            if isinstance(csi, str):
                rx.bad += 1
                continue
            counter, angle, slots = csi

            # Which packet is this CSI from? The FPGA's counter says, as long as it found every packet. If it missed some,
            # the CSI fits the truth of a later packet better.
            n, fits = ((counter - rx.first) & 0xFFFFFFFF) + missed, []
            for skip in range(6):
                if n + skip < len(tx.log):
                    fits.append((csi_quality(slots, scene[tx.log[n + skip]][1], 5)[0] - (3 if skip else 0), skip))
            if not fits or max(fits)[0] < 10:                        # lost our place: look through the last half second
                end = len(tx.log)
                recent = {tx.log[k]: k for k in range(max(0, end - 10 - int(sent / (now - start) / 2)), end)}
                fits = [(csi_quality(slots, scene[step][1], 5)[0], k - n) for step, k in recent.items()]
            missed += max(fits)[1]
            step = tx.log[n + max(fits)[1]]
            _, truth, metres = scene[step]
            quality = csi_quality(slots, truth, 5)[0]
            qualities.append(quality)

            speeds = [s for s in speeds if now - s[0] < 1.0] + [(now, back)]
            per_s = (back - speeds[0][1]) / max(now - speeds[0][0], 1e-3)
            size = np.abs(slots) / max(np.sqrt(np.mean(np.abs(slots) ** 2)), 1e-9)
            true = np.abs([complex(*h) for h in truth.H])
            true = true / np.sqrt(np.mean(true ** 2))

            cols, lines = shutil.get_terminal_size((120, 30))
            w = 2 if cols >= 7 + 53 * 2 + 1 else 1
            rows = max(5, (lines - 8) // 2)
            if now >= next_line:
                history, next_line = [draw_history(size, w)] + history[:max(3, lines - 8 - rows) - 1], now + HISTORY_S
            page = [f"\x1b[1m{mode}\x1b[0m   Ctrl+C stops",
                    f"WiFi packets sent {sent:<9,} CSI back {back:<9,} \x1b[1m{per_s:,.0f} CSI per second\x1b[0m",
                    f"reflection +{metres:4.1f} m    CFO {bar16_to_hz(angle) / 1e3:+6.1f} kHz (true {truth.cfo_hz / 1e3:+6.1f})    "
                    f"CSI quality {quality:4.1f} dB", ""]
            page += draw_bars(size, true, rows, w) + [axis(w), ""] + [("  now  " if i == 0 else "       ") + h for i, h in enumerate(history)]
            sys.stdout.write("\x1b[H" + "\x1b[K\n".join(page) + "\x1b[K\x1b[J")
            sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        print("\x1b[?25h\x1b[?1049l", end="", flush=True)            # back to the normal screen

    tx.running = False
    tx.join()
    rx.last = max(rx.last, time.perf_counter())
    while time.perf_counter() - rx.last < 0.5:
        time.sleep(0.05)
    rx.running = False
    rx.join()
    sock.close()
    rx_sock.close()

    sent = len(tx.log)
    if not rx.count:
        sys.exit(f"Sent {sent} WiFi packets, no CSI came back. Does python csi_test.py{' --dc' if a.dc else ''} work?\n"
                 + ("SW[0] must be down and SW[1] up (only LEDG5 on)." if a.dc else "Both switches must be down (with SW[1] up, use --dc)."))
    made = ((rx.newest - rx.first) & 0xFFFFFFFF) + 1                 # the FPGA counts every CSI it makes
    print(f"WiFi packets sent     {sent:,}")
    print(f"CSI packets back      {rx.count:,}   ({100 * rx.count / sent:.2f} %)")
    if made > rx.count:
        print(f"lost on the way back  {made - rx.count:,}   (made by the FPGA, never reached this script)")
    if sent > made:
        print(f"no CSI made           {sent - made:,}   (not found by the FPGA, or lost on the way there)")
    if rx.bad:
        print(f"damaged               {rx.bad:,}")
    if qualities:
        print(f"CSI quality           {np.mean(qualities):.1f} dB on average, {min(qualities):.1f} dB at worst ({len(qualities):,} drawn)")
    if rx.count == sent and not rx.bad:
        print("\nEvery packet came back.")


if __name__ == "__main__":
    main()
