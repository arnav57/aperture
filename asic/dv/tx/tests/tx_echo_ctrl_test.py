"""Block test for the echo path (top = tx_echo_ctrl).

    python run.py -tb tx -top tx_echo_ctrl -test tx_echo_ctrl_test --no-waves

The test plays both Ethernet sides: packets arrive on rx_* (with gaps), and the transmit side takes one header, then the bytes
of one packet, stalling at random. Every packet must come out unchanged, with its own header.

  echo_basic_test     a few packets, nobody stalls
  echo_random_test    40 packets of 1..60 bytes with random gaps and stalls on both sides
  echo_disabled_test  en_i = 0: rx_tready_o must stay high (the CSI core never waits) and nothing may be sent

Checked on every clock: payload only while a header is open, a request or byte that is not taken holds still, busy_o is high
exactly while a packet is open.
"""
import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer


async def start(dut, en):
    for s in (dut.rx_tdata_i, dut.rx_tvalid_i, dut.rx_tlast_i, dut.hdr_ready_i, dut.tready_i):
        s.value = 0
    dut.en_i.value = en
    dut.rstn_i.value = 0
    cocotb.start_soon(Clock(dut.clk_i, 8, unit="ns").start())
    await Timer(50, "ns")
    dut.rstn_i.value = 1
    await FallingEdge(dut.clk_i)


def bit(sig, name):
    assert sig.value.is_resolvable, f"{name} is X or Z: is it driven?"
    return int(sig.value)


async def echo(dut, packets, p_rx=1.0, p_hdr=1.0, p_tx=1.0, seed=1):
    """Pushes packets in and returns what comes out. p_*: chance per clock that a side is willing."""
    rng = np.random.default_rng(seed)
    todo = [(b, n == len(p) - 1) for p in packets for n, b in enumerate(p)]
    out, cur, opened, offered, held = [], bytearray(), False, False, None
    clocks, limit = 0, 200 + int(60 * len(todo) / min(p_rx, p_hdr, p_tx))
    while len(out) < len(packets):
        assert clocks < limit, (f"stuck after {clocks} clocks: {len(out)} of {len(packets)} packets out, "
                                f"{'a packet is open' if opened else 'waiting for a header'}")
        clocks += 1
        offered = bool(todo) and (offered or rng.random() < p_rx)             # valid must stay up until the byte is taken
        dut.rx_tvalid_i.value = int(offered)
        dut.rx_tdata_i.value, dut.rx_tlast_i.value = (todo[0][0], int(todo[0][1])) if offered else (0xEE, 1)
        hdr_ready, tx_ready = bool(rng.random() < p_hdr), bool(rng.random() < p_tx)
        dut.hdr_ready_i.value, dut.tready_i.value = int(hdr_ready), int(tx_ready and opened)
        await Timer(1, "ns")                                                   # the outputs may depend on these inputs
        hdr, valid, rx_ready = bit(dut.hdr_valid_o, "hdr_valid_o"), bit(dut.tvalid_o, "tvalid_o"), bit(dut.rx_tready_o, "rx_tready_o")
        assert bit(dut.busy_o, "busy_o") == opened, f"busy_o is {int(not opened)} while a packet is {'open' if opened else 'not open'}"
        assert not (hdr and opened), "hdr_valid_o is high in the middle of a packet"
        assert opened or not valid, "tvalid_o is high before the header was accepted"
        now = ("header",) if hdr else (int(dut.tdata_o.value), int(dut.tlast_o.value)) if valid else None
        assert held is None or now == held, f"{held} was not taken yet, but changed to {now}"
        moved = bool(valid) and tx_ready
        assert bool(offered and rx_ready) == moved, ("a byte was taken from RX without being sent: it is lost" if not moved
                                                     else "a byte was sent but not taken from RX: it will be sent twice")
        held = now if (hdr and not hdr_ready) or (valid and not tx_ready) else None
        if moved:
            cur.append(now[0])
            if now[1]:
                out.append(bytes(cur))
                cur, opened = bytearray(), False
            todo.pop(0)
            offered = False
        elif hdr and hdr_ready:
            opened = True
        await FallingEdge(dut.clk_i)
    dut.rx_tvalid_i.value = 0
    return out, clocks


@cocotb.test()
async def echo_basic_test(dut):
    await start(dut, en=1)
    packets = [bytes(range(10, 30)), b"\x55", bytes(range(100, 108))]
    out, clocks = await echo(dut, packets)
    assert out == packets, f"got {[p.hex() for p in out]}, expected {[p.hex() for p in packets]}"
    dut._log.info(f"{sum(map(len, packets))} bytes in {len(packets)} packets took {clocks} clocks")


@cocotb.test()
async def echo_random_test(dut):
    await start(dut, en=1)
    rng = np.random.default_rng(int(getattr(cocotb, "RANDOM_SEED", 1) or 1))
    for p_rx, p_hdr, p_tx in ((0.3, 1, 1), (1, 0.1, 1), (1, 1, 0.3), (0.5, 0.3, 0.5)):
        packets = [rng.integers(0, 256, int(rng.integers(1, 61)), dtype=np.uint8).tobytes() for _ in range(10)]
        out, _ = await echo(dut, packets, p_rx, p_hdr, p_tx, seed=int(rng.integers(1 << 30)))
        bad = [n for n, (a, b) in enumerate(zip(out, packets)) if a != b]
        assert not bad, f"packet {bad[0]} is wrong: got {out[bad[0]].hex()}, expected {packets[bad[0]].hex()}"
    dut._log.info("40 packets correct")


@cocotb.test()
async def echo_disabled_test(dut):
    await start(dut, en=0)
    rng = np.random.default_rng(3)
    for _ in range(200):
        for s in (dut.rx_tvalid_i, dut.rx_tlast_i, dut.hdr_ready_i, dut.tready_i):
            s.value = int(rng.integers(2))
        dut.rx_tdata_i.value = int(rng.integers(256))
        await Timer(1, "ns")
        assert bit(dut.rx_tready_o, "rx_tready_o") == 1, "rx_tready_o must stay high when echo is off, or the CSI core loses data"
        for s, n in ((dut.hdr_valid_o, "hdr_valid_o"), (dut.tvalid_o, "tvalid_o"), (dut.busy_o, "busy_o")):
            assert bit(s, n) == 0, f"{n} is high although echo is off"
        await FallingEdge(dut.clk_i)
