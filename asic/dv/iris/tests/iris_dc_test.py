"""Different cable modes: data goes into ENET1 and comes out of ENET0 (sw_dc_i on), with a second PC on ENET0.

    python run.py -tb iris -top iris_top -test iris_dc_test --no-waves

  dct_test   through: WiFi packets into ENET1, every CSI must leave ENET0 as one correct UDP packet, nothing leaves ENET1
  dce_test   echo:    every UDP packet into ENET1 must leave ENET0 unchanged, at gigabit line rate and with random lengths.
             Then sw_dc_i is flipped while packets keep coming: every packet must come back whole, on one cable or the other.
In both, the FPGA has to find the second PC's MAC address by itself (ARP on ENET0).
"""
import os

import cocotb
import numpy as np
from cocotb.triggers import Timer
from cocotbext.eth import GmiiFrame

from dv.common.wifi.delivery import Packetizer
from dv.common.wifi.drivers import ReceivingPc, UdpRgmiiDriver
from dv.common.wifi.env import IrisEnv, load_scenario
from dv.common.wifi.monitors import NetMonitor, ValidStreamMonitor
from dv.common.wifi.probes import DP_CLK_PERIOD_PS
from dv.common.wifi.scoreboard import Scoreboard
from dv.iris.seq import iris_powerup_seq


@cocotb.test()
async def dct_test(dut):
    cfg = load_scenario("smoke")
    cfg.packets = 6
    env = IrisEnv(dut, cfg, seed=int(os.environ.get("APERTURE_SEED", "1")), stray_every=4, dc=True)
    results, summary = await env.run()
    Scoreboard.assert_no_hard_fails(results, summary)
    assert env.udp_stats["correct"] == len(results), f"{env.udp_stats['correct']} correct CSI packets for {len(results)} WiFi packets"


@cocotb.test()
async def dce_test(dut):
    rng = np.random.default_rng(2)
    pc1, pc0 = UdpRgmiiDriver(dut, Packetizer()), ReceivingPc(dut, Packetizer())
    clock = ValidStreamMonitor(None, None, None, DP_CLK_PERIOD_PS)              # only for its cycle counter
    net1 = NetMonitor(pc1.phy.tx, clock, on_arp=pc1.answer_arp)
    net0 = NetMonitor(pc0.phy.tx, clock, on_arp=pc0.answer_arp)
    await iris_powerup_seq(dut, enet0_idle=False)
    net1.start()
    net0.start()
    await pc1.arp_handshake(net1)
    dut.sw_echo_i.value = 1
    dut.sw_dc_i.value = 1
    await Timer(1, "us")
    assert (int(dut.echo_mode_o.value), int(dut.dc_mode_o.value)) == (1, 1), "echo_mode_o and dc_mode_o should both be on"

    async def send(n):
        data = rng.integers(0, 256, n, dtype=np.uint8).tobytes()
        await pc1.phy.rx.send(GmiiFrame.from_payload(pc1.frame(data)))
        return data

    async def collect(want):
        """Waits for the last packets, checks the addresses, returns (payloads from ENET0, payloads from ENET1)."""
        await pc1.phy.rx.wait()
        for _ in range(80):
            if len(net0.udp) + len(net1.udp) >= want:
                break
            await Timer(1, "us")
        await Timer(3, "us")
        out = []
        for net, pc in ((net0, pc0), (net1, pc1)):
            assert not net.bad, f"{len(net.bad)} frames with a bad FCS on {pc.ENET}"
            for f in net.udp:
                got = (f.dst_mac, f.dst_ip, f.dport, f.src_mac, f.src_ip, f.sport)
                exp = (pc.SRC_MAC, pc.SRC_IP, pc.SPORT, pc.DST_MAC, pc.DST_IP, pc.DPORT)
                assert not f.errors and got == exp, f"{pc.ENET}: {f.errors or 'wrong address'}: got {got}, expected {exp}"
            out.append([f.payload for f in net.udp])
            net.udp.clear()
        return out

    for name, sizes, gap in (("line rate", [1472] * 30, 0), ("random lengths", rng.integers(1, 1473, 20), 1500)):
        sent = []
        for n in sizes:
            sent.append(await send(int(n)))
            if gap:
                await Timer(gap, "ns")
        a, b = await collect(len(sent))
        assert not b, f"{name}: {len(b)} packets came out of ENET1, but different cable mode is on"
        assert len(a) == len(sent), f"{name}: {len(a)} packets came out of ENET0, {len(sent)} were sent"
        bad = [n for n, (x, y) in enumerate(zip(a, sent)) if x != y]
        assert not bad, f"{name}: packets {bad[:10]} are different"
        dut._log.info(f"{name}: {len(sent)}/{len(sent)} packets came out of ENET0 unchanged")

    sent = []
    for n in range(60):
        sent.append(await send(400))
        if n % 5 == 4:
            dut.sw_dc_i.value = 1 - int(dut.sw_dc_i.value)
        await Timer(int(rng.integers(0, 3000)), "ns")
    a, b = await collect(len(sent))
    assert a and b, f"{len(a)} packets on ENET0 and {len(b)} on ENET1: the switch did nothing?"
    for got, port in ((a, "ENET0"), (b, "ENET1")):
        pos = [sent.index(g) if g in sent else None for g in got]
        assert None not in pos, f"{port}: a packet came out that was never sent like that (cut in half?)"
        assert pos == sorted(pos), f"{port}: packets came out in the wrong order"
    assert sorted(a + b) == sorted(sent), f"{len(sent)} packets sent, {len(a) + len(b)} came back"
    dut._log.info(f"flipping cables: {len(a)} packets on ENET0, {len(b)} on ENET1, all {len(sent)} whole")
