"""Block test for the CSI sender (top = tx_ctrl).

    python run.py -tb tx -top tx_ctrl -test tx_ctrl_test --no-waves

The test plays csi_buf (1 cc read delay) and the Ethernet block (header handshake, then a byte stream that can stall).
Every packet must be exactly the 432 bytes described in dv/common/wifi/csi_udp.py.

  tx_ctrl_basic_test    Ethernet always ready: one byte per clock, 432 clocks without a gap
  tx_ctrl_stall_test    a stall on every single byte in turn, long ones on the first and the last byte
  tx_ctrl_random_test   25 packets with random stalls, random CSI and random CFO angles
  tx_ctrl_skip_test     fft_done pulses while busy: the packet counter must show the gap, the packet being sent must not change

Checked on every clock: no payload before the header is accepted, tvalid/tdata/tlast hold still during a stall, the header
request holds until it is accepted, and busy_o covers the whole send.
"""
import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from dv.common.wifi.csi_udp import N_SLOTS, PAYLOAD_BYTES, build_payload, explain_difference

LO, HI = -(1 << 31), (1 << 31) - 1


def always(_):
    return True


class TxTb:
    def __init__(self, dut):
        self.dut = dut
        self.rng = np.random.default_rng(int(getattr(cocotb, "RANDOM_SEED", 1) or 1))
        self.slots = np.zeros((N_SLOTS, 2), np.int64)
        self.count = 0

    async def start(self):
        d = self.dut
        for s in (d.fft_done_i, d.csi_done_i, d.cfo_angle_i, d.csi_rd_data_i, d.hdr_ready_i, d.tready_i):
            s.value = 0
        d.rstn_i.value = 0
        cocotb.start_soon(Clock(d.clk_i, 8, unit="ns").start())
        await Timer(50, "ns")
        d.rstn_i.value = 1
        await FallingEdge(d.clk_i)
        cocotb.start_soon(self._csi_buf())
        return self

    async def _csi_buf(self):
        while True:
            await FallingEdge(self.dut.clk_i)
            a = int(self.dut.csi_rd_addr_o.value)
            i, q = (int(v) & 0xFFFFFFFF for v in self.slots[a]) if a < N_SLOTS else (0xDEADBEEF, 0xDEADBEEF)
            await RisingEdge(self.dut.clk_i)
            self.dut.csi_rd_data_i.value = (i << 32) | q

    async def fft_done(self):
        """The FFT of a new packet finished."""
        self.dut.fft_done_i.value = 1
        await FallingEdge(self.dut.clk_i)
        self.dut.fft_done_i.value = 0
        self.count += 1

    async def packet(self, slots, angle, tready=always, hdr_wait=0, fft_at=()):
        """One CSI from fft_done to the last byte. tready(n) is asked on every clock, n = bytes sent so far.
        fft_at: byte counts at which another fft_done arrives. Returns (payload, clocks from first to last byte)."""
        d = self.dut
        self.slots = np.array(slots)
        await self.fft_done()
        for _ in range(4):
            await FallingEdge(d.clk_i)
        assert not int(d.busy_o.value), "busy_o is high before csi_done_i"
        expect_count = self.count
        d.csi_done_i.value = 1
        d.cfo_angle_i.value = int(angle) & 0xFFFF
        await FallingEdge(d.clk_i)
        d.csi_done_i.value = 0
        d.cfo_angle_i.value = 0x5A5A                 # the next packet may change this at any time

        out, hdr_done, held, clocks, first, fft_at = bytearray(), False, None, 0, None, set(fft_at)
        limit = 2000 + 40 * PAYLOAD_BYTES
        while True:
            assert clocks < limit, f"stuck: {len(out)} of {PAYLOAD_BYTES} bytes after {clocks} clocks, header accepted: {hdr_done}"
            hdr, valid, busy = (int(s.value) for s in (d.hdr_valid_o, d.tvalid_o, d.busy_o))
            assert busy, f"busy_o dropped after {len(out)} bytes"
            if hdr_done:
                assert not hdr, "hdr_valid_o is still high after the header was accepted: that opens a second packet"
            else:
                assert not valid, "tvalid_o is high before the header was accepted"
                assert hdr, "hdr_valid_o must stay high until hdr_ready_i"
            now = None
            if valid:
                assert d.tdata_o.value.is_resolvable, f"tdata_o has unknown bits (X or Z) at byte {len(out)}"
                now = (int(d.tdata_o.value), int(d.tlast_o.value))
            if held is not None:
                assert now == held, f"byte {len(out)} changed while Ethernet was stalling: {held} -> {now} (tdata, tlast)"
            hdr_ready = clocks >= hdr_wait
            ready = bool(tready(len(out))) if hdr_done else bool(clocks & 1)
            d.hdr_ready_i.value = int(hdr_ready)
            d.tready_i.value = int(ready)
            fire = len(out) in fft_at
            fft_at.discard(len(out))
            d.fft_done_i.value = int(fire)
            self.count += fire
            held = now if valid and not ready else None
            finished = False
            if valid and ready:
                first = clocks if first is None else first
                out.append(now[0])
                finished = bool(now[1])
                assert finished or len(out) < PAYLOAD_BYTES, f"no tlast_o on byte {PAYLOAD_BYTES - 1}"
            hdr_done = hdr_done or bool(hdr and hdr_ready)
            await FallingEdge(d.clk_i)
            clocks += 1
            if finished:
                break
        d.fft_done_i.value = 0
        d.hdr_ready_i.value = 1                      # Ethernet waits with its ready high, so leftovers would show
        d.tready_i.value = 1
        for _ in range(12):
            assert not (int(d.tvalid_o.value) or int(d.hdr_valid_o.value) or int(d.busy_o.value)), \
                "tvalid_o, hdr_valid_o and busy_o must be low once the last byte is taken"
            await FallingEdge(d.clk_i)
        d.hdr_ready_i.value = 0
        d.tready_i.value = 0
        diff = explain_difference(bytes(out), build_payload(expect_count, angle, slots))
        assert diff is None, diff
        return bytes(out), clocks - first

    def random_slots(self):
        return self.rng.integers(LO, HI, (N_SLOTS, 2), endpoint=True)


NUMBERED = np.stack([0x1000 + np.arange(N_SLOTS), 0x2000 + np.arange(N_SLOTS)], axis=1)      # slot n = (0x1000 + n, 0x2000 + n)


@cocotb.test()
async def tx_ctrl_basic_test(dut):
    tb = await TxTb(dut).start()
    payload, clocks = await tb.packet(NUMBERED, angle=-1234)
    dut._log.info(f"header words: {payload[:8].hex()} {payload[8:16].hex()}, first slot: {payload[16:24].hex()}")
    assert clocks == PAYLOAD_BYTES, f"{clocks} clocks for {PAYLOAD_BYTES} bytes, expected one byte per clock"
    await tb.packet(np.full((N_SLOTS, 2), LO), angle=-32768)
    await tb.packet(np.full((N_SLOTS, 2), HI), angle=32767)


@cocotb.test()
async def tx_ctrl_stall_test(dut):
    tb = await TxTb(dut).start()
    seen = {}

    def every_byte_once(n):                      # refuse each byte the first time it is offered
        seen[n] = seen.get(n, 0) + 1
        return seen[n] > (20 if n in (0, PAYLOAD_BYTES - 1) else 1)

    await tb.packet(NUMBERED, angle=77, tready=every_byte_once, hdr_wait=30)
    await tb.packet(NUMBERED, angle=78)


@cocotb.test()
async def tx_ctrl_random_test(dut):
    tb = await TxTb(dut).start()
    for n in range(25):
        p = float(tb.rng.choice([0.1, 0.5, 0.9]))
        await tb.packet(tb.random_slots(), int(tb.rng.integers(-32768, 32768)),
                        tready=lambda _: tb.rng.random() < p, hdr_wait=int(tb.rng.integers(0, 20)))
    dut._log.info("25 packets correct")


@cocotb.test()
async def tx_ctrl_skip_test(dut):
    tb = await TxTb(dut).start()
    first, _ = await tb.packet(tb.random_slots(), 5, fft_at=(0, 100, 431))
    second, _ = await tb.packet(tb.random_slots(), 6)
    a, b = (int.from_bytes(p[4:8], "big") for p in (first, second))
    assert b - a == 4, f"3 CSIs were skipped while busy, so the counter should go up by 4, got {a} -> {b}"
