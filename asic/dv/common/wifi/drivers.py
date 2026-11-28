"""UDP stimulus into iris_top through the ENET1 RGMII pins (cocotbext-eth virtual PHY)."""
from __future__ import annotations

import logging

from cocotbext.eth import GmiiFrame, RgmiiPhy
from scapy.layers.inet import IP, UDP
from scapy.layers.l2 import Ether

from .delivery import DeliveryLog, Packetizer


class UdpRgmiiDriver:
    SRC_MAC, DST_MAC = "00:11:22:33:44:55", "02:00:00:00:00:00"   # DST = ethernet_core local_mac
    SRC_IP, DST_IP = "192.168.1.100", "192.168.1.128"            # DST = ethernet_core local_ip
    SPORT, DPORT = 5000, 6000

    def __init__(self, dut, packetizer: Packetizer):
        self.packetizer = packetizer
        self.log = logging.getLogger("cocotb.iris.udp_driver")
        self.phy = RgmiiPhy(
            dut.ENET1_TX_DATA, dut.ENET1_TX_EN, dut.ENET1_GTX_CLK,    # DUT -> PHY
            dut.ENET1_RX_DATA, dut.ENET1_RX_DV, dut.ENET1_RX_CLK,     # PHY -> DUT
            speed=1e9,
        )
        self.phy.rx.ifg = packetizer.ifg_bytes
        # cocotbext-eth logs every frame (with payload) at INFO: thousands of KB-long lines that
        # slow the sim and bury the DVIP output. Keep only warnings and errors.
        for sig in (dut.ENET1_RX_DATA, dut.ENET1_TX_DATA):
            logging.getLogger(f"cocotb.{sig._path}").setLevel(logging.WARNING)
        self._hdr = Ether(src=self.SRC_MAC, dst=self.DST_MAC) / IP(src=self.SRC_IP, dst=self.DST_IP) \
            / UDP(sport=self.SPORT, dport=self.DPORT)

    def frame(self, payload: bytes) -> bytes:
        return bytes(self._hdr / payload)

    async def send(self, stream) -> DeliveryLog:
        payloads, log = self.packetizer.split(stream)
        self.log.info("sending %d samples in %d UDP payloads (%d dropped, %d with junk bytes)",
                      stream.n_samples, log.payloads_sent, log.payloads_dropped, log.payloads_with_junk)
        for p in payloads:
            await self.phy.rx.send(GmiiFrame.from_payload(self.frame(p.data)))
        await self.phy.rx.wait()
        return log
