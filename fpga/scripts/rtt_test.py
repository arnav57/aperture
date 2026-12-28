"""Round trip time: PC -> FPGA -> PC, one packet at a time.

    python rtt_test.py --dc            CSI (SW[0] down): send the end of a WiFi preamble, wait for its CSI
    python rtt_test.py --dc --echo     echo (SW[0] up): the same trip without the DSP, so mostly the PC's own delay
    leave out --dc for one cable (SW[1] down)

The clock starts just before the UDP packet that holds the end of the LTF is sent (the last samples the CSI needs), and stops
when Python has the reply. That includes Windows and the network adapters on both ways. CSI minus echo is roughly the DSP.
"""
import argparse
import socket
import sys
import time

import numpy as np

from csi_live import make_scene
from csi_test import DC_FPGA, PAYLOAD_BYTES, open_dc_socket, open_socket

WARM_UP = 20                                # not counted: ARP, caches
LTF_END_UDP = 1                             # the LTF ends at sample 620, 368 samples per UDP packet


def main():
    ap = argparse.ArgumentParser(description="Measure the round trip time through the FPGA.")
    ap.add_argument("--dc", action="store_true", help="different cable: replies come back on the cable in ENET0")
    ap.add_argument("--echo", action="store_true", help="echo mode (SW[0] up) instead of CSI")
    ap.add_argument("--count", type=int, default=2000, help="number of round trips (default 2000)")
    ap.add_argument("--fpga-ip", default="192.168.1.128")
    a = ap.parse_args()

    fpga = (a.fpga_ip, 6000)
    sock, _ = open_socket(fpga, 5000)
    rx, source = (open_dc_socket(), DC_FPGA) if a.dc else (sock, fpga)
    rx.settimeout(0.2)
    scene = [s[0] for s in make_scene(30, 1)]

    times, lost = [], 0
    for n in range(WARM_UP + a.count):
        if a.echo:
            before, timed, after = [], n.to_bytes(4, "big") * (PAYLOAD_BYTES // 4), []      # as long as a CSI packet
        else:
            udp = scene[n % len(scene)]
            before, timed, after = udp[:LTF_END_UDP], udp[LTF_END_UDP], udp[LTF_END_UDP + 1:]
        for p in before:
            sock.sendto(p, fpga)
        start = time.perf_counter()
        sock.sendto(timed, fpga)
        took = None
        try:
            while took is None:
                data, addr = rx.recvfrom(4096)
                now = time.perf_counter()
                if addr != source:
                    continue
                if len(data) != PAYLOAD_BYTES or (data == timed) != a.echo:
                    if not a.echo and len(data) == len(timed):
                        sys.exit("The FPGA is in echo mode: put SW[0] down, or use --echo.")
                    continue                                         # a late reply to an earlier packet
                took = now - start
        except socket.timeout:
            pass
        except OSError as e:                                         # Windows reports "port unreachable" here
            if getattr(e, "winerror", None) != 10054:
                raise
        for p in after:
            sock.sendto(p, fpga)
        if n >= WARM_UP:
            if took is None:
                lost += 1
            else:
                times.append(took * 1e6)
        elif n == WARM_UP - 1 and took is None:
            sys.exit("No replies. Check the switches: SW[0] " + ("up" if a.echo else "down") + ", SW[1] " + ("up" if a.dc else "down") + ".")
    sock.close()
    rx.close()

    t = np.array(times)
    if not t.size:
        sys.exit("No replies.")
    print(f"{'echo' if a.echo else 'CSI'}, {'different' if a.dc else 'same'} cable: {t.size} round trips" + (f", {lost} without a reply" if lost else ""))
    for name, v in (("fastest", t.min()), ("typical (median)", np.median(t)), ("99 % are under", np.percentile(t, 99)), ("slowest", t.max())):
        print(f"  {name:<18}{v:8.0f} us")


if __name__ == "__main__":
    main()
