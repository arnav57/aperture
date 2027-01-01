# Chip with pads, step 4: pad wires (DEF) + real pad and core layouts + power rings -> GDS and a picture.
#   klayout -zz -rd tech_file=.. -rd tlef=.. -rd io_dir=pdk/io -rd chip=build/chip -rd core_gds=build/iris_asic_top.gds -r chip/4_gds.py
import pya, os
p = os.path.abspath
tech = pya.Technology(); tech.load(p(tech_file))
opts = tech.load_layout_options
opts.lefdef_config.lef_files = [p(tlef), p(f"{chip}/core.lef"), p(f"{io_dir}/lef/sky130_ef_io.lef")]
opts.lefdef_config.macro_resolution_mode = 2        # only reference the blocks, their GDS comes below
opts.lefdef_config.read_lef_with_def = False        # or core.lef is read twice
ly = pya.Layout()
ly.read(p(f"{chip}/iris_chip.def"), opts)
top = ly.cell("iris_chip")
for c in ly.each_cell():
    if c.cell_index() != top.cell_index() and not c.name.upper().startswith("VIA"): c.clear()
masters = [c.name for c in ly.each_cell() if c.is_empty()]
lib = pya.Layout()                                  # all real layouts together: pad cells refer to cells in other files
for f in (f"{io_dir}/gds/sky130_fd_io.gds", f"{io_dir}/gds/sky130_ef_io.gds", f"{io_dir}/gds/sky130_ef_io__gpiov2_pad_wrapped.gds", core_gds):
    lib.read(p(f))
for name in masters: ly.cell(name).copy_tree(lib.cell(name))
GDS = {"met3": (70, 20), "via3": (70, 44), "met4": (71, 20), "via4": (71, 44), "met5": (72, 20)}
CUT = {"via3": (0.2, 0.4, 0.09), "via4": (0.8, 1.6, 0.4)}     # cut size, pitch, margin
for l in open(p(f"{chip}/power.txt")):
    n, *r = l.split(); x1, y1, x2, y2 = map(float, r); li = ly.layer(*GDS[n])
    if n not in CUT: top.shapes(li).insert(pya.DBox(x1, y1, x2, y2)); continue
    s, pitch, m = CUT[n]
    nx, ny = int((x2 - x1 - 2 * m - s) / pitch) + 1, int((y2 - y1 - 2 * m - s) / pitch) + 1
    if nx < 1 or ny < 1: continue
    ox, oy = (x1 + x2 - (nx - 1) * pitch - s) / 2, (y1 + y2 - (ny - 1) * pitch - s) / 2
    name = f"PWR_{n}"; c = ly.cell(name) or ly.create_cell(name)
    if c.is_empty(): c.shapes(li).insert(pya.DBox(0, 0, s, s))
    g = lambda v: round(v / 0.005) * 0.005
    top.insert(pya.DCellInstArray(c.cell_index(), pya.DTrans(g(ox), g(oy)), pya.DVector(pitch, 0), pya.DVector(0, pitch), nx, ny))
empty = sorted({c.name for c in ly.each_cell() if c.is_empty()})
print("empty cells:", empty[:10])
save = pya.SaveLayoutOptions(); save.select_cell(top.cell_index())
ly.write(p(f"{chip}/iris_chip.gds"), save)
print("die", top.dbbox(), "->", f"{chip}/iris_chip.gds", os.path.getsize(p(f"{chip}/iris_chip.gds")) // 1000000, "MB")
