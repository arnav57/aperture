"""Echo test: sends random UDP packets to the FPGA and checks that every one comes back unchanged.
Put SW[0] UP first (LEDG4 lights up). Put it back DOWN for csi_test.py.

    python echo_test.py                          1000 packets, slowly
    python echo_test.py --rate 640               at the speed of real 20 MSPS IQ (640 Mbit/s)
    python echo_test.py --packets 20000 --rate 640
    python echo_test.py --dc                     different cable: SW[1] up too, packets come back on the cable in ENET0

It tests the cable, the PHY, the FPGA pins, the Ethernet block and its RX filter, without any signal processing.
"""
import argparse
import struct
import time

import numpy as np

from csi_test import DC_FPGA, Receiver, open_dc_socket, open_socket


def main():
    ap = argparse.ArgumentParser(description="Send random UDP packets to the FPGA in echo mode and compare what comes back.")
    ap.add_argument("--packets", type=int, default=1000)
    ap.add_argument("--size", type=int, default=1472, help="bytes per packet, 4 to 1472 (default 1472)")
    ap.add_argument("--rate", type=float, default=20.0, help="Mbit/s, 0 = flat out (default 20)")
    ap.add_argument("--dc", action="store_true", help="different cable: packets come back on the cable in ENET0")
    ap.add_argument("--fpga-ip", default="192.168.1.128")
    a = ap.parse_args()
    if not 4 <= a.size <= 1472:
        raise SystemExit("--size must be 4 to 1472")

    rng = np.random.default_rng()
    pool = [rng.integers(0, 256, a.size - 4, dtype=np.uint8).tobytes() for _ in range(64)]
    start_id = int(rng.integers(1 << 31))                      # so packets of an earlier run cannot be mistaken for ours
    out = [struct.pack(">I", (start_id + n) & 0xFFFFFFFF) + pool[n % 64] for n in range(a.packets)]
    fpga = (a.fpga_ip, 6000)
    sock, pc_ip = open_socket(fpga, 5000)
    rx_sock = open_dc_socket() if a.dc else sock
    replies_from = DC_FPGA if a.dc else fpga
    rx = Receiver(rx_sock)
    rx.start()
    print(f"PC {pc_ip}:5000 -> FPGA {a.fpga_ip}:6000, {a.packets} packets of {a.size} bytes ...")
    gap = a.size * 8 / (a.rate * 1e6) if a.rate else 0.0
    t0 = time.perf_counter()
    for n, p in enumerate(out):
        if gap:
            while (left := t0 + n * gap - time.perf_counter()) > 0:
                time.sleep(left - 0.002 if left > 0.003 else 0)
        sock.sendto(p, fpga)
    speed = a.packets * a.size * 8 / max(time.perf_counter() - t0, 1e-9) / 1e6
    rx.last = time.perf_counter()
    while time.perf_counter() - rx.last < 0.5:
        time.sleep(0.05)
    rx.running = False
    rx.join()
    sock.close()
    rx_sock.close()

    ok, damaged, foreign, order, last = set(), 0, 0, 0, -1
    for data, addr in rx.packets:
        n = (struct.unpack(">I", data[:4])[0] - start_id) & 0xFFFFFFFF if len(data) >= 4 else a.packets
        if addr != replies_from or n >= a.packets:
            foreign += 1
        elif data != out[n]:
            damaged += 1
        else:
            order += n < last
            last = n
            ok.add(n)
    print(f"sent at {speed:.0f} Mbit/s\n")
    print(f"came back unchanged   {len(ok)}/{a.packets}")
    print(f"never came back       {a.packets - len(ok) - damaged}")
    print(f"damaged               {damaged}")
    if order or foreign:
        print(f"out of order {order}, not one of ours {foreign}")
    if len(ok) == a.packets and not (damaged or order or foreign):
        print("\nALL GOOD")
    elif not rx.packets:
        print("\nNothing came back. Is SW[0] up and LEDG4 on? Does arp -a show the FPGA?\n"
              + ("Different cable: is SW[1] up and LEDG5 on?" if a.dc else "Is SW[1] down? With it up, packets come back on ENET0 (use --dc)."))
    elif foreign and all(len(d) == 432 for d, _ in rx.packets):
        print("\nThose are CSI packets: the FPGA is not in echo mode. Put SW[0] up.")
    elif not damaged:
        print("\nPackets were lost but none damaged. Try a lower --rate: if that fixes it, the PC could not keep up.")
    raise SystemExit(0 if len(ok) == a.packets and not (damaged or order or foreign) else 1)


if __name__ == "__main__":
    main()
