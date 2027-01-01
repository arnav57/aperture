# Chip with pads, step 2: decide where everything goes.
# Writes chip/iris_chip.v (28 signal pads + the core), chip/place.tcl (OpenROAD) and chip/power.txt (KLayout).
#
# The pad ring is for show: the pads' control pins are not tied off and I/O timing was never checked.
import os, sys
out = os.path.join(os.environ.get("BUILD", "build"), "chip")
W = 2600.0                                     # die side in um
CORE = (260.82, 260.44)                        # core position, on the routing tracks
RINGS = {"POWER": (217.0, 231.0), "GROUND": (235.0, 249.0)}    # distance of the two power rings from the die edge
GPIO, GPIO_D, PWR_D = "sky130_ef_io__gpiov2_pad_wrapped", 210.965, 197.965      # pad depths
SUPPLY = ["vccd", "vssd", "vddio", "vccd", "vssio", "vssd", "vdda", "vccd", "vssa", "vssd", "vddio", "vssio"]

pins, stripes = [], []
for l in open(f"{out}/core.txt"):
    f = l.split()
    if f[0] == "die": cw, ch = float(f[1]), float(f[2])
    if f[0] == "pin": pins.append((f[1], f[2], float(f[3]), float(f[4])))
    if f[0] == "stripe": stripes.append((f[1], f[2], *map(float, f[3:])))

def around(p):
    """Position along the core's edge, counterclockwise from the top middle."""
    x, y = p[2], p[3]
    d = {"n": ch - y, "w": x, "s": y, "e": cw - x}
    s = min(d, key=d.get)
    return {"n": cw / 2 - x if x <= cw / 2 else 2 * cw + 2 * ch + cw / 2 - x, "w": cw / 2 + ch - y,
            "s": cw / 2 + ch + x, "e": cw / 2 + ch + cw + y}[s]
pins.sort(key=around)                          # pads in the same order as the pins: wires never have to cross
assert len(pins) == 28, len(pins)

# 10 pads per side, power pads at 2, 5 and 8. Sides counterclockwise, starting at the top middle
slots = [("n", k) for k in range(5, -1, -1)][1:] + [("w", k) for k in range(9, -1, -1)] + [("s", k) for k in range(10)] \
      + [("e", k) for k in range(10)] + [("n", k) for k in range(9, 4, -1)]
lo = {"n": 204.0, "s": 200.0, "w": 204.0, "e": 200.0}                   # corner pads are 200 x 204, so spans differ
orient = {"n": "R0", "w": "R90", "s": "R180", "e": "R270"}
inst, wires, straps, place = [], [], [], []
sig, sup, used = iter(pins), iter(SUPPLY), {s: [] for s in "nwse"}
for side, k in slots:
    power = k in (2, 5, 8)
    width = 75.0 if power else 80.0
    gap = (2196 - 7 * 80 - 3 * 75) / 11
    at = round(lo[side] + gap * (k + 1) + sum(75.0 if j in (2, 5, 8) else 80.0 for j in range(k)))
    used[side].append((at, at + width))
    depth = PWR_D if power else GPIO_D
    x, y = {"n": (at, W - depth), "s": (at, 0.0), "w": (0.0, at), "e": (W - depth, at)}[side]
    if power:
        name = next(sup); cell = f"sky130_ef_io__{name}_{'lvc' if name in ('vccd', 'vssd') else 'hvc'}_pad"
        iname = f"p_{name}_{side}{k}"
        inst.append(f"    {cell} {iname} ();")
        if name in ("vccd", "vssd"): straps.append(("POWER" if name == "vccd" else "GROUND", side, at))
    else:
        pin, kind, _, _ = next(sig)
        iname = "p_" + pin.replace("[", "_").replace("]", "")
        cell, net = GPIO, iname[2:] + "_w"
        wires.append((net, pin, kind))
        inst.append(f"    {GPIO} {iname} (.PAD({pin}), .{'IN' if kind == 'INPUT' else 'OUT'}({net}));")
    place.append(f"put {iname} {cell} {x} {y} {orient[side]}")

corner = "sky130_ef_io__corner_pad"
place += [f"put c_ne {corner} {W-200} {W-204} R0", f"put c_nw {corner} 0 {W-200} R90", f"put c_sw {corner} 0 0 R180", f"put c_se {corner} {W-204} 0 R270"]
n = 0
for side in "nwse":                            # close the ring: fill every gap between pads
    hi = lo[side] + 2196
    pos = lo[side]
    for a, b in sorted(used[side]) + [(hi, hi)]:
        while pos < a:
            s = next(v for v in (20, 10, 5, 1) if pos + v <= a)
            x, y = {"n": (pos, W - PWR_D), "s": (pos, 0.0), "w": (0.0, pos), "e": (W - PWR_D, pos)}[side]
            place.append(f"put f_{n} sky130_ef_io__com_bus_slice_{s}um {x} {y} {orient[side]}"); n += 1; pos += s
        pos = b
place.append(f"put core iris_asic_top {CORE[0]} {CORE[1]} R0")

ports = {}
for _, pin, kind in wires:
    ports.setdefault(pin.split("[")[0], [kind, 0]); ports[pin.split("[")[0]][1] += 1
v = ["module iris_chip (", ",\n".join(f"    {'input' if k == 'INPUT' else 'output'} {'[%d:0] ' % (c - 1) if c > 1 else ''}{p}" for p, (k, c) in ports.items()), ");"]
v += [f"    wire {w};" for w, _, _ in wires] + inst + ["    iris_asic_top core ("]
conn = []
for p, (k, c) in ports.items():
    bits = sorted((pin, w) for w, pin, _ in wires if pin.split("[")[0] == p)
    conn.append(f"        .{p}({'{' + ', '.join(w for _, w in reversed(bits)) + '}' if c > 1 else bits[0][1]})")
v += [",\n".join(conn), "    );", "endmodule"]
open(f"{out}/iris_chip.v", "w").write("\n".join(v) + "\n")

# Power: shapes for KLayout as "layer x1 y1 x2 y2", vias as the overlap of two shapes
L = []
def box(layer, x1, y1, x2, y2): L.append(f"{layer} {min(x1,x2):.3f} {min(y1,y2):.3f} {max(x1,x2):.3f} {max(y1,y2):.3f}")
blocked = []
for net, (a, b) in RINGS.items():
    for y1, y2 in ((a, b), (W - b, W - a)): box("met5", a, y1, W - a, y2)
    for x1, x2 in ((a, b), (W - b, W - a)):
        box("met4", x1, a, x2, W - a)
        for y1, y2 in ((a, b), (W - b, W - a)): box("via4", x1, y1, x2, y2)
for net, side, at in straps:                   # supply pad (met3 pins at its inner edge) -> ring
    a, b = RINGS[net]
    for o1, o2 in ((1.0, 24.0), (51.0, 74.0)):
        s1, s2 = at + o1, at + o2
        d1, d2 = PWR_D - 1, PWR_D + 6          # via stack just outside the pad
        def r(layer, da, db):
            if side == "s": box(layer, s1, da, s2, db)
            if side == "n": box(layer, s1, W - db, s2, W - da)
            if side == "w": box(layer, da, s1, db, s2)
            if side == "e": box(layer, W - db, s1, W - da, s2)
        r("met3", d1, d2); r("via3", PWR_D + 1, d2); r("met4", PWR_D + 0.5, d2)
        if side in "ns": r("met4", PWR_D + 0.5, b); r("via4", a, b)
        else: r("via4", PWR_D + 1, d2); r("met5", PWR_D + 0.5, b); r("via4", a, b)
        m = 1.0
        blocked.append({"s": (s1-m, d1, s2+m, d2+m), "n": (s1-m, W-d2-m, s2+m, W-d1), "w": (d1, s1-m, d2+m, s2+m), "e": (W-d2-m, s1-m, W-d1, s2+m)}[side])
for net, layer, x1, y1, x2, y2 in set(stripes):  # core stripes -> ring
    a, b = RINGS[net]
    X1, Y1, X2, Y2 = x1 + CORE[0], y1 + CORE[1], x2 + CORE[0], y2 + CORE[1]
    if layer == "met4" and y2 - y1 > ch * 0.9:
        box("met4", X1, a, X2, Y1); box("via4", X1, a, X2, b); box("met4", X1, Y2, X2, W - a); box("via4", X1, W - b, X2, W - a)
    if layer == "met5" and x2 - x1 > cw * 0.9:
        box("met5", a, Y1, X1, Y2); box("via4", a, Y1, b, Y2); box("met5", X2, Y1, W - a, Y2); box("via4", W - b, Y1, W - a, Y2)
open(f"{out}/power.txt", "w").write("\n".join(L) + "\n")
place += [f"keepout met3 {a:.3f} {b:.3f} {c:.3f} {d:.3f}" for a, b, c, d in blocked]
open(f"{out}/place.tcl", "w").write("\n".join(place) + "\n")
print(f"{len(pins)} signal pads, {len(SUPPLY)} supply pads, {n} fillers, die {W:.0f} x {W:.0f} um")
