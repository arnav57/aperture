"""UDP stimulus into iris_top through the ENET1 RGMII pins (cocotbext-eth virtual PHY)."""
from __future__ import annotations

import logging

import numpy as np
from cocotb.triggers import Timer
from cocotbext.eth import GmiiFrame, RgmiiPhy
from scapy.layers.inet import IP, UDP
from scapy.layers.l2 import ARP, Ether

from .delivery import DeliveryLog, Packetizer


class UdpRgmiiDriver:
    SRC_MAC, DST_MAC = "00:11:22:33:44:55", "02:00:00:00:00:00"   # DST = ethernet_core local_mac
    SRC_IP, DST_IP = "192.168.1.100", "192.168.1.128"            # DST = ethernet_core local_ip
    SPORT, DPORT = 5000, 6000
    ENET = "ENET1"                 # FPGA port this PC is plugged into

    def __init__(self, dut, packetizer: Packetizer):
        self.packetizer = packetizer
        self.log = logging.getLogger("cocotb.iris.udp_driver")
        def pin(name):
            return getattr(dut, f"{self.ENET}_{name}")

        self.phy = RgmiiPhy(
            pin("TX_DATA"), pin("TX_EN"), pin("GTX_CLK"),    # DUT -> PHY
            pin("RX_DATA"), pin("RX_DV"), pin("RX_CLK"),     # PHY -> DUT
            speed=1e9,
        )
        self.phy.rx.ifg = packetizer.ifg_bytes
        self.phy.rx.queue_occupancy_limit_frames = 1    # keep the queue short, so ARP replies do not wait behind all the IQ
        # cocotbext-eth logs every frame (with payload) at INFO: thousands of KB-long lines that
        # slow the sim and bury the DVIP output. Keep only warnings and errors.
        for sig in (pin("RX_DATA"), pin("TX_DATA")):
            logging.getLogger(f"cocotb.{sig._path}").setLevel(logging.WARNING)
        self._hdr = Ether(src=self.SRC_MAC, dst=self.DST_MAC) / IP(src=self.SRC_IP, dst=self.DST_IP) \
            / UDP(sport=self.SPORT, dport=self.DPORT)

    def frame(self, payload: bytes) -> bytes:
        return bytes(self._hdr / payload)

    def stray_frames(self, seed: int):
        """Endless UDP traffic that is not for the FPGA: what a Windows PC sends by itself, plus the right IP on a
        wrong port and the right port on a wrong IP. Odd lengths and loud bytes, so a leak would be obvious."""
        kinds = [("01:00:5e:00:00:fb", "224.0.0.251", 5353), ("01:00:5e:7f:ff:fa", "239.255.255.250", 1900),
                 ("ff:ff:ff:ff:ff:ff", "192.168.1.255", 137), (self.DST_MAC, self.DST_IP, self.DPORT + 1),
                 ("ff:ff:ff:ff:ff:ff", "192.168.1.255", self.DPORT)]
        rng = np.random.default_rng([int(seed), 0x57A1])
        n = 0
        while True:
            mac, ip, port = kinds[n % len(kinds)]
            data = bytes(rng.integers(0, 256, int(rng.integers(1, 300)), dtype=np.uint8))
            yield bytes(Ether(src="00:11:22:33:44:66", dst=mac) / IP(src="192.168.1.77", dst=ip) / UDP(sport=port, dport=port) / data)
            n += 1

    async def arp_handshake(self, net_mon, timeout_us: int = 20):
        """Ask who has the FPGA's IP, like a PC does before its first packet. The FPGA must answer, and it learns
        the PC's MAC address from the question, which it needs to send anything back."""
        await Timer(6, "us")          # after reset arp_cache clears itself for 512 clocks and ignores everything it is told
        ask = Ether(src=self.SRC_MAC, dst="ff:ff:ff:ff:ff:ff") / ARP(op=1, hwsrc=self.SRC_MAC, psrc=self.SRC_IP, pdst=self.DST_IP)
        await self.phy.rx.send(GmiiFrame.from_payload(bytes(ask)))
        for _ in range(timeout_us):
            await Timer(1, "us")
            if any(a.oper == 2 for a in net_mon.arp):
                break
        reply = [a for a in net_mon.arp if a.oper == 2]
        assert reply, f"the FPGA did not answer an ARP request for {self.DST_IP} within {timeout_us} us"
        got, exp = (reply[0].sha, reply[0].spa, reply[0].tpa), (self.DST_MAC, self.DST_IP, self.SRC_IP)
        assert got == exp, f"wrong ARP reply (FPGA MAC, FPGA IP, PC IP): {got}, expected {exp}"
        self.log.info("ARP: PC asked for %s, FPGA answered %s", self.DST_IP, reply[0].sha)

    async def answer_arp(self, req):
        """The PC's answer when the FPGA asks for its MAC address."""
        if req.oper != 1 or req.tpa != self.SRC_IP:
            return
        self.log.info("ARP: FPGA asked for %s, PC answers %s", self.SRC_IP, self.SRC_MAC)
        ans = Ether(src=self.SRC_MAC, dst=req.sha) / ARP(op=2, hwsrc=self.SRC_MAC, psrc=self.SRC_IP, hwdst=req.sha, pdst=req.spa)
        await self.phy.rx.send(GmiiFrame.from_payload(bytes(ans)))

    async def send(self, stream, stray_every: int = 0, seed: int = 0) -> DeliveryLog:
        """stray_every = N: after every N IQ payloads, one UDP packet that the FPGA must ignore."""
        payloads, log = self.packetizer.split(stream)
        strays, self.strays_sent = self.stray_frames(seed), 0
        self.log.info("sending %d samples in %d UDP payloads (%d dropped, %d with junk bytes)",
                      stream.n_samples, log.payloads_sent, log.payloads_dropped, log.payloads_with_junk)
        for n, p in enumerate(payloads):
            await self.phy.rx.send(GmiiFrame.from_payload(self.frame(p.data)))
            if stray_every and n % stray_every == stray_every - 1:
                await self.phy.rx.send(GmiiFrame.from_payload(next(strays)))
                self.strays_sent += 1
        await self.phy.rx.wait()
        return log


class ReceivingPc(UdpRgmiiDriver):
    """The PC on the second cable (different cable modes): only listens, and answers the FPGA's ARP question.
    The addresses are the parameters of I_enet_0 in iris_top."""
    SRC_MAC, DST_MAC = "00:11:22:33:44:77", "02:00:00:00:00:01"   # DST = LOCAL_MAC
    SRC_IP, DST_IP = "192.168.2.10", "192.168.2.128"             # SRC = TX_DEST_IP, DST = LOCAL_IP
    SPORT, DPORT = 5001, 5001                                    # SPORT = TX_DEST_PORT, DPORT = TX_SRC_PORT
    ENET = "ENET0"
