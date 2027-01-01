# GDS -> PNG with only the metal layers, drawn large and shrunk so that wire density shows up as brightness.
#   klayout -zz -rd gds=build/chip/iris_chip.gds -rd out=chip.png -r chip/5_picture.py
# Options: -rd box=x1,y1,x2,y2 (um, default whole chip)  -rd size=3000 (pixels)  -rd over=4 (oversampling)
import pya
try: size = int(size)
except NameError: size = 3000
try: over = int(over)
except NameError: over = 4
LAYERS = [(67, 20, 0x2b3a67), (68, 20, 0x2f6fb0), (69, 20, 0x19a7a0), (70, 20, 0x6fcf73), (71, 20, 0xe8a33d), (72, 20, 0xf3dc8c)]   # li1, met1 .. met5
lv = pya.LayoutView()
lv.load_layout(gds, False); lv.clear_layers()
for l, d, c in LAYERS:
    p = pya.LayerPropertiesNode(); p.source = f"{l}/{d}@1"
    p.fill_color = p.frame_color = c; p.dither_pattern = 0; p.width = 0; p.transparent = False
    lv.insert_layer(lv.end_layers(), p)
lv.max_hier()
for k, v in (("background-color", "#07090f"), ("grid-visible", "false"), ("text-visible", "false"), ("cell-box-visible", "false"), ("draw-array-border-instances", "false")):
    lv.set_config(k, v)
try: b = pya.DBox(*[float(v) for v in box.split(",")])
except NameError: b = lv.active_cellview().cell.dbbox()
lv.save_image_with_options(out, size, size, 0, over, 0, b, False)
print("wrote", out)
