# 3D view of a small patch of the chip (KLayout's 2.5d view):
#   klayout -nc -e -rm chip/view3d.py                             a busy patch of the core
#   klayout -nc -e -rd box=700,700,715,715 -rm chip/view3d.py     any other patch: x1,y1,x2,y2 in um, keep it under about 30 um
# Drag to turn, mouse wheel to zoom, untick layers on the right to peel the chip open.
import pya, os
try: gds
except NameError: gds = "build/chip/iris_chip.gds"
try: box
except NameError: box = "1460,540,1480,560"
ly = pya.Layout(); ly.read(gds)
b = pya.DBox(*[float(v) for v in box.split(",")])
patch = ly.cell(ly.clip(ly.top_cell().cell_index(), b)); patch.flatten(True)
mw = pya.Application.instance().main_window()
view = mw.view(mw.create_view())
new = view.cellview(view.create_layout(True)).layout()
new.dbu = ly.dbu
cell = new.create_cell("patch"); cell.copy_tree(patch)
view.active_cellview().cell = cell
view.add_missing_layers(); view.max_hier(); view.zoom_fit()
pya.Macro(os.path.abspath("chip/sky130.lyd25")).run()
