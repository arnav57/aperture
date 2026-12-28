"""Echo mode through the real Ethernet pins of iris_top.

    python run.py -tb iris -top iris_top -test iris_echo_test --no-waves

With sw_echo_i on, every UDP packet the PC sends to the FPGA must come back unchanged:
  1. 30 full-size packets back to back at gigabit line rate (nothing may be dropped), with stray broadcasts in between
  2. 30 packets of random length
  3. the switch is flipped on and off while packets keep coming: every packet comes back whole or not at all
  4. switch off: nothing comes back any more
"""
import cocotb
import numpy as np
from cocotb.triggers import RisingEdge, Timer
from cocotbext.eth import GmiiFrame

from dv.common.wifi.delivery import Packetizer
from dv.common.wifi.drivers import UdpRgmiiDriver
from dv.common.wifi.monitors import NetMonitor, ValidStreamMonitor
from dv.common.wifi.probes import DP_CLK_PERIOD_PS
from dv.iris.seq import iris_powerup_seq


@cocotb.test()
async def iris_echo_test(dut):
    rng = np.random.default_rng(1)
    pc = UdpRgmiiDriver(dut, Packetizer())
    clock = ValidStreamMonitor(None, None, None, DP_CLK_PERIOD_PS)              # only for its cycle counter
    net = NetMonitor(pc.phy.tx, clock, on_arp=pc.answer_arp)
    await iris_powerup_seq(dut)
    net.start()
    await pc.arp_handshake(net)
    strays = pc.stray_frames(1)

    def payload(n):
        return rng.integers(0, 256, n, dtype=np.uint8).tobytes()

    async def send(data):
        await pc.phy.rx.send(GmiiFrame.from_payload(pc.frame(data)))

    async def settle(want=None):
        await pc.phy.rx.wait()
        for _ in range(60):
            if want is not None and len(net.udp) >= want:
                break
            await Timer(1, "us")
        await Timer(3, "us")
        got = [f.payload for f in net.udp]
        wrong = [(f.errors, f.dst_mac, f.dst_ip, f.dport, f.src_ip, f.sport) for f in net.udp
                 if f.errors or (f.dst_mac, f.dst_ip, f.dport, f.src_ip, f.sport)
                 != (pc.SRC_MAC, pc.SRC_IP, pc.SPORT, pc.DST_IP, pc.DPORT)]
        assert not wrong, f"bad checksum or address on an echoed packet: {wrong[0]}"
        assert not net.bad, f"{len(net.bad)} frames with a bad FCS"
        net.udp.clear()
        return got

    def compare(got, sent, name):
        assert len(got) == len(sent), f"{name}: {len(got)} packets came back, {len(sent)} were sent"
        for n, (a, b) in enumerate(zip(got, sent)):
            assert a == b, (f"{name}: packet {n} is different: {len(a)} bytes back, {len(b)} sent, first difference at byte "
                            f"{next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))}")
        dut._log.info(f"{name}: {len(sent)}/{len(sent)} packets came back unchanged")

    async def set_mode(on):
        dut.sw_echo_i.value = on
        for _ in range(200):
            await RisingEdge(dut.dp_clk)
            if int(dut.echo_mode_o.value) == on:
                return
        raise AssertionError(f"echo_mode_o did not become {on} within 200 clocks of the switch, with nothing being sent")

    await set_mode(1)
    sent = [payload(1472) for _ in range(30)]
    for n, p in enumerate(sent):
        await send(p)
        if n % 4 == 3:
            await pc.phy.rx.send(GmiiFrame.from_payload(next(strays)))
    compare(await settle(len(sent)), sent, "line rate")

    sent = [payload(int(rng.integers(1, 1473))) for _ in range(30)]
    for p in sent:
        await send(p)
        await Timer(int(rng.integers(500, 3000)), "ns")
    compare(await settle(len(sent)), sent, "random lengths")

    flips = 0

    async def flip():
        nonlocal flips
        while True:
            await Timer(int(rng.integers(2000, 30000)), "ns")
            dut.sw_echo_i.value = 1 - int(dut.sw_echo_i.value)
            flips += 1

    task = cocotb.start_soon(flip())
    sent = [payload(400) for _ in range(80)]
    for p in sent:
        await send(p)
        await Timer(int(rng.integers(0, 2000)), "ns")
    await pc.phy.rx.wait()
    task.cancel()
    got = await settle()
    pos = 0
    for n, g in enumerate(got):                                                  # got must be a subset of sent, in order
        while pos < len(sent) and sent[pos] != g:
            pos += 1
        assert pos < len(sent), f"flipping the switch: packet {n} that came back ({len(g)} bytes) is not one that was sent"
        pos += 1
    assert 0 < len(got) < len(sent), f"{len(got)} of {len(sent)} came back: the switch did nothing?"
    dut._log.info(f"flipping the switch: {flips} flips, {len(got)}/{len(sent)} packets came back, all of them whole")

    await set_mode(0)
    for _ in range(5):
        await send(payload(400))
    assert not await settle(), "packets still came back with the switch off"
    dut._log.info("switch off: nothing comes back")
