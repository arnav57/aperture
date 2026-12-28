"""Board test: send generated WiFi packets to the FPGA over Ethernet and check the CSI that comes back.

    python csi_test.py                         1 WiFi packet, slowly
    python csi_test.py --packets 20            20 packets, the same ones as iris_stf_det_test
    python csi_test.py --packets 20 --rate 20  the same at real-time speed (20 million samples per second)
    python csi_test.py --scenario corners_level_low --packets 20
    python csi_test.py --packets 20 --dc       different cable mode: SW[1] up, second cable in ENET0

The IQ comes from the simulation's generator (asic/dv/common/wifi), so the true channel and CFO of every packet are known.
PC setup: Ethernet port at 192.168.1.x / 255.255.255.0, cable in ENET1. Needs numpy and pyyaml.

A packet passes if its CSI is close to the true channel (within 4 dB of what the noise allows) and its CFO is within 15 kHz.
Speed does not matter to the FPGA, it only counts samples: pauses between UDP packets are invisible to it.
"""
import argparse
import socket
import struct
import sys
import threading
import time
from pathlib import Path

import numpy as np

ASIC = Path(__file__).resolve().parents[2] / "asic"
sys.path.insert(0, str(ASIC))

from dv.common.wifi.csi_udp import MAGIC, N_SLOTS, PAYLOAD_BYTES     # noqa: E402
from dv.common.wifi.delivery import Packetizer                       # noqa: E402
from dv.common.wifi.phy import USED_K                                # noqa: E402
from dv.common.wifi.scenario import Range, Scenario, ScenarioConfig  # noqa: E402
from dv.common.wifi.truth import bar16_to_hz, wrap16                 # noqa: E402


class Receiver(threading.Thread):
    """Collects every UDP packet that arrives on the socket."""

    def __init__(self, sock):
        super().__init__(daemon=True)
        self.sock, self.packets, self.running, self.last = sock, [], True, time.perf_counter()

    def run(self):
        self.sock.settimeout(0.1)
        while self.running:
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError as e:                     # Windows reports "port unreachable" here; anything else ends the test
                if self.running and getattr(e, "winerror", None) != 10054:
                    print(f"receive error: {e}")
                continue
            self.last = time.perf_counter()
            self.packets.append((data, addr))


def parse_csi(data):
    """432 bytes -> (counter, CFO angle, 52 complex slots), or a string saying what is wrong."""
    if len(data) != PAYLOAD_BYTES:
        return f"{len(data)} bytes instead of {PAYLOAD_BYTES}"
    magic, counter, angle = struct.unpack(">IIh", data[:10])
    if magic != MAGIC:
        return f"magic number {magic:08x} instead of {MAGIC:08x}"
    if any(data[10:16]):
        return f"padding is not zero: {data[10:16].hex()}"
    iq = np.frombuffer(data, dtype=">i4", offset=16).reshape(N_SLOTS, 2).astype(float)
    return counter, angle, iq[:, 0] + 1j * iq[:, 1]


def csi_quality(slots, truth, pushback):
    """(SNR in dB of the CSI against the true channel, LTF position error in samples). One common gain is fitted out."""
    true = np.array([complex(*h) for h in truth.H])
    best = (-np.inf, 0)
    for late in range(-2, 4 + truth.channel_span):
        shift = late - pushback                                      # window start relative to the first LTS
        est = slots * np.exp(-2j * np.pi * USED_K * shift / 64)
        g = np.vdot(true, est) / np.vdot(true, true).real
        if g == 0:
            continue
        err = np.sum(np.abs(est / g - true) ** 2)
        snr = 10 * np.log10(np.sum(np.abs(true) ** 2) / max(err, 1e-12))
        if snr > best[0]:
            best = (float(snr), late)
    return best


def match(rx_angles, truths, tol_hz):
    """Pair CSIs with WiFi packets, both in order, by their CFO. Returns {rx index: packet index}."""
    n, m = len(rx_angles), len(truths)
    err = np.array([[abs(bar16_to_hz(wrap16(a - t.cfo_angle))) for t in truths] for a in rx_angles]).reshape(n, m)
    best = [[(0, 0.0)] * (m + 1) for _ in range(n + 1)]              # (pairs, -total error)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            c = max(best[i - 1][j], best[i][j - 1])
            if err[i - 1, j - 1] <= tol_hz:
                p = best[i - 1][j - 1]
                c = max(c, (p[0] + 1, p[1] - err[i - 1, j - 1]))
            best[i][j] = c
    pairs, i, j = {}, n, m
    while i and j:
        if best[i][j] == best[i - 1][j]:
            i -= 1
        elif best[i][j] == best[i][j - 1]:
            j -= 1
        else:
            i, j = i - 1, j - 1
            pairs[i] = j
    return pairs


def open_socket(fpga, pc_port):
    """UDP socket on the PC's address that is on the FPGA's network. Returns (socket, that address)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.connect(fpga)
    pc_ip = probe.getsockname()[0]
    probe.close()
    net = fpga[0].rsplit(".", 1)[0]
    if pc_ip.rsplit(".", 1)[0] != net:
        sys.exit(f"The PC would use {pc_ip} to reach {fpga[0]}: that is not the FPGA's network.\n"
                 f"Give the Ethernet port an address like {net}.10, and check that the cable is in.")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    sock.bind((pc_ip, pc_port))
    return sock, pc_ip


DC_PC, DC_FPGA = ("192.168.2.10", 5001), ("192.168.2.128", 5001)     # second cable: TX_DEST_* / LOCAL_IP of I_enet_0 in iris_top


def open_dc_socket():
    """Socket for the second cable (different cable modes): only receives."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    try:
        sock.bind(DC_PC)
    except OSError:
        sys.exit(f"No network port on this PC has the address {DC_PC[0]}. Set it on the port that goes to ENET0 (cmd as administrator):\n"
                 f'  netsh interface ip set address name="Ethernet 2" static {DC_PC[0]} 255.255.255.0')
    return sock


def send_stream(sock, addr, payloads, rate_msps):
    """Sends all payloads at rate_msps million samples per second (0 = flat out). Returns the rate it managed."""
    start, sent = time.perf_counter(), 0
    for p in payloads:
        if rate_msps:
            due = start + sent / (rate_msps * 1e6)
            while (left := due - time.perf_counter()) > 0:
                if left > 0.003:
                    time.sleep(left - 0.002)                         # sleep is coarse on Windows, spin for the rest
        sock.sendto(p.data, addr)
        sent += p.n_samples
    return sent / max(time.perf_counter() - start, 1e-9) / 1e6


def main():
    ap = argparse.ArgumentParser(description="Send generated WiFi packets to the FPGA and check the returned CSI.")
    ap.add_argument("--packets", type=int, default=1, help="number of WiFi packets (default 1)")
    ap.add_argument("--scenario", default="smoke", help="name under asic/dv/iris/scenarios, or a .yaml path (default smoke)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rate", type=float, default=1.0, help="million samples per second, 20 = real time, 0 = flat out (default 1)")
    ap.add_argument("--fpga-ip", default="192.168.1.128")
    ap.add_argument("--fpga-port", type=int, default=6000)
    ap.add_argument("--pc-port", type=int, default=5000)
    ap.add_argument("--dc", action="store_true", help="different cable: the CSI comes back on the cable in ENET0")
    ap.add_argument("--save", metavar="FILE.npz", help="save the CSI, the true channels and the CFOs")
    a = ap.parse_args()

    path = Path(a.scenario)
    cfg = ScenarioConfig.from_yaml(path if path.suffix else ASIC / "dv" / "iris" / "scenarios" / f"{a.scenario}.yaml")
    cfg.packets = a.packets
    stream = Scenario(cfg, a.seed).build()
    payloads, _ = Packetizer(int(cfg.packetizer["payload_bytes"])).split(stream)
    truths = stream.truths

    fpga = (a.fpga_ip, a.fpga_port)
    sock, pc_ip = open_socket(fpga, a.pc_port)
    rx_sock = open_dc_socket() if a.dc else sock
    replies_from = DC_FPGA if a.dc else fpga
    rx = Receiver(rx_sock)
    rx.start()

    print(f"PC {pc_ip}:{a.pc_port} -> FPGA {fpga[0]}:{fpga[1]}" + (f", CSI on the second cable at {DC_PC[0]}:{DC_PC[1]}" if a.dc else ""))
    print(f"sending {len(truths)} WiFi packets: {stream.n_samples} samples in {len(payloads)} UDP packets ...")
    speed = send_stream(sock, fpga, payloads, a.rate)
    rx.last = time.perf_counter()
    while time.perf_counter() - rx.last < 0.5:                       # done once nothing has come back for half a second
        time.sleep(0.05)
    rx.running = False
    rx.join()
    sock.close()
    rx_sock.close()
    print(f"sent at {speed:.2f} million samples per second, {len(rx.packets)} UDP packets came back\n")

    good, problems = [], []
    for data, addr in rx.packets:
        p = parse_csi(data)
        if addr != replies_from:
            problems.append(f"a packet came from {addr[0]}:{addr[1]}, not from the FPGA (ignored)")
        elif isinstance(p, str):
            problems.append(f"bad CSI packet: {p}")
        else:
            good.append(p)

    tol = float(cfg.checks["cfo_err_hz_max"])
    pairs = match([g[1] for g in good], truths, tol)
    by_packet = {v: k for k, v in pairs.items()}
    passed, saved = 0, []
    if good:
        print("WiFi packet  counter   CFO true / measured (kHz)   CSI quality / limit (dB)")
        for n, t in enumerate(truths):
            if n not in by_packet:
                print(f"{n:>11}        -   {t.cfo_hz / 1e3:>8.1f} / {'-':>6}                                      NO CSI")
                continue
            counter, angle, slots = good[by_packet[n]]
            snr, late = csi_quality(slots, t, int(cfg.checks["lts_pushback"]))
            limit = t.snr_db + 10 * np.log10(2 * 64 / 52)
            ok = snr >= limit - float(cfg.checks["csi_margin_db"])
            passed += ok
            print(f"{n:>11}  {counter:>7}   {t.cfo_hz / 1e3:>8.1f} / {bar16_to_hz(angle) / 1e3:>6.1f}            "
                  f"{snr:>8.1f} / {limit:<6.1f}             {'pass' if ok else 'FAIL'}"
                  + (f"  (LTF {late:+d} samples)" if late else ""))
            saved.append((n, counter, bar16_to_hz(angle), t.cfo_hz, snr, slots, [complex(*h) for h in t.H]))
    for k, g in enumerate(good):
        if k not in pairs:
            problems.append(f"CSI with counter {g[0]} matches no WiFi packet (CFO {bar16_to_hz(g[1]) / 1e3:.1f} kHz)")
    for p, q in zip(good, good[1:]):
        gap = (q[0] - p[0]) & 0xFFFFFFFF
        if gap != 1:
            problems.append(f"packet counter jumps from {p[0]} to {q[0]}"
                            + (f": {gap - 1} CSI packets were lost or skipped" if 1 < gap < 1000 else ""))
    print()
    for line in problems[:20]:
        print("! " + line)
    if a.save and saved:
        n, c, cm, ct, snr, est, true = zip(*saved)
        np.savez(a.save, packet=n, counter=c, cfo_hz=cm, cfo_true_hz=ct, csi_snr_db=snr, csi=est, true=true, subcarrier=USED_K)
        print(f"saved to {a.save}")
    ok = passed == len(truths) and not problems
    print(f"{passed}/{len(truths)} correct" + ("   ALL GOOD" if ok else ""))
    if not rx.packets:
        print("\nNothing came back. Check in this order:\n"
              f"  1. arp -a shows {a.fpga_ip} as 02-00-00-00-00-00 (ping it first; the ping itself always times out)\n"
              "  2. Windows Firewall: allow python on public networks\n"
              "  3. press KEY0 to reset the FPGA, wait 5 seconds, run this again\n"
              + ("  -  different cable: is SW[1] up (LEDG5 on), and does the port to ENET0 say 1.0 Gbps?\n" if a.dc else
                 "  -  is SW[1] down? With it up, the CSI goes out of ENET0 (use --dc)\n") +
              "  4. Wireshark on the Ethernet port, filter 'udp.port == 6000': do the CSI packets reach the PC at all?")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
