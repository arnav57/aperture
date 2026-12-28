"""Shows what one CSI packet looks like: sends one generated WiFi packet to the FPGA and prints what comes back.

    python csi_print.py                 channel C (some echoes), so the CSI has a shape
    python csi_print.py --channel A     no echoes: a flat line
    python csi_print.py --channel F     strong echoes: deep dips
    python csi_print.py --seed 7        a different room
    python csi_print.py --bytes         also print the 432 raw bytes

One line per subcarrier:
    k           subcarrier number, 312.5 kHz apart (0 is not used by WiFi)
    I, Q        the two integers the FPGA sent
    size        sqrt(I^2 + Q^2): how strongly this frequency gets through the room
    angle       how much this frequency is turned, in degrees
    the bar     size as a picture, # = measured by the FPGA, | = the true channel
"""
import argparse
import time

import numpy as np

from csi_test import (Packetizer, Range, Receiver, Scenario, ScenarioConfig, USED_K, csi_quality, open_socket, parse_csi,
                      send_stream)
from dv.common.wifi.truth import bar16_to_hz

BAR = 50


def main():
    ap = argparse.ArgumentParser(description="Print one CSI packet from the FPGA, one line per subcarrier.")
    ap.add_argument("--channel", default="C", choices=list("ABCDEF"), help="A = no echoes ... F = strongest echoes (default C)")
    ap.add_argument("--snr", type=float, default=30.0, help="signal to noise ratio in dB (default 30)")
    ap.add_argument("--seed", type=int, default=1, help="a different seed is a different room")
    ap.add_argument("--bytes", action="store_true", help="also print the raw UDP payload")
    ap.add_argument("--fpga-ip", default="192.168.1.128")
    a = ap.parse_args()

    cfg = ScenarioConfig(name="print", packets=1, channels=[a.channel], snr_db=Range(a.snr, a.snr), cfo_hz=Range(-96e3, 96e3))
    stream = Scenario(cfg, a.seed).build()
    truth = stream.truths[0]
    fpga = (a.fpga_ip, 6000)
    sock, _ = open_socket(fpga, 5000)
    rx = Receiver(sock)
    rx.start()
    send_stream(sock, fpga, Packetizer().split(stream)[0], 1.0)
    end = time.perf_counter() + 1.0
    while not rx.packets and time.perf_counter() < end:
        time.sleep(0.01)
    rx.running = False
    rx.join()
    sock.close()
    if not rx.packets:
        raise SystemExit("No CSI came back. If python csi_test.py works, the FPGA did not detect this packet: "
                         "try another --seed, a higher --snr or a milder --channel.")
    data = rx.packets[0][0]
    csi = parse_csi(data)
    if isinstance(csi, str):
        raise SystemExit(f"bad CSI packet: {csi}")
    counter, angle, slots = csi

    if a.bytes:
        print("raw payload, 16 bytes per line:")
        for n in range(0, len(data), 16):
            print(f"  {n:4d}  {data[n:n + 8].hex(' ')}   {data[n + 8:n + 16].hex(' ')}")
        print()

    true = np.array([complex(*h) for h in truth.H])
    snr, late = csi_quality(slots, truth, 5)
    # the averaging window starts a few samples early: that only turns the angles, by a known amount per subcarrier
    est = slots * np.exp(-2j * np.pi * USED_K * (late - 5) / 64)
    gain = np.vdot(true, est) / np.vdot(true, true).real
    top = max(np.abs(slots).max(), np.abs(true * gain).max())
    print(f"packet counter {counter}, CFO {bar16_to_hz(angle) / 1e3:.1f} kHz (true {truth.cfo_hz / 1e3:.1f}), "
          f"channel {a.channel}, CSI quality {snr:.1f} dB\n")
    print("  k        I        Q     size  angle")
    for k, s, e, t in zip(USED_K, slots, est, true):
        if k == 1:
            print("  0   (not used)")
        n, m = int(round(BAR * abs(s) / top)), int(round(BAR * abs(t * gain) / top))
        bar = list(("#" * n).ljust(BAR + 1))
        bar[m] = "|"
        print(f"{k:+3d} {int(s.real):8d} {int(s.imag):8d} {abs(s):8.0f} {np.degrees(np.angle(e / gain)):+6.0f}  {''.join(bar).rstrip()}")
    print("\n# = measured by the FPGA, | = the true channel")


if __name__ == "__main__":
    main()
