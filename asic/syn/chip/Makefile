# iris_chip: the finished core inside a real sky130 pad ring (for show, see chip/2_ring.py).
# Run from asic/syn, after `make gds`:
#
#   make -f chip/Makefile            -> build/chip/iris_chip.gds and iris_chip.png
#   make -f chip/Makefile view       open it in KLayout
#
# Kept apart from the main Makefile on purpose: changing that one reruns the whole core.
PDK_DIR  ?= pdk/orfs/flow/platforms/sky130hd
IO_DIR   ?= pdk/io
OPENROAD ?= openroad
KLAYOUT  ?= klayout
TOP       = iris_asic_top
OUT      ?= build
C         = $(OUT)/chip
IO_URL    = https://github.com/fossi-foundation/ciel-releases/releases/download/sky130-fa87f8f4bbcc7255b6f0c0fb506960f531ae2392/sky130_fd_io.tar.zst
export TOP PDK_DIR IO_DIR
export BUILD := $(OUT)
OR = $(OPENROAD) -exit -no_splash -threads max

.PHONY: all view
all: $(C)/iris_chip.png

# the real pad layouts (50 MB download)
$(IO_DIR)/gds/sky130_fd_io.gds:
	mkdir -p $(IO_DIR)
	curl -L $(IO_URL) | tar --zstd -xm -C $(IO_DIR) --strip-components=3 sky130A/libs.ref/sky130_fd_io/gds sky130A/libs.ref/sky130_fd_io/lef

$(C)/core.txt: $(OUT)/5_final.odb chip/1_abstract.tcl
	$(OR) chip/1_abstract.tcl
$(C)/place.tcl: $(C)/core.txt chip/2_ring.py
	python3 chip/2_ring.py
$(C)/iris_chip.def: $(C)/place.tcl chip/3_route.tcl $(IO_DIR)/gds/sky130_fd_io.gds
	$(OR) chip/3_route.tcl
$(C)/iris_chip.gds: $(C)/iris_chip.def chip/4_gds.py $(OUT)/$(TOP).gds
	$(KLAYOUT) -zz -rd tech_file=$(PDK_DIR)/sky130hd.lyt -rd tlef=$(PDK_DIR)/lef/sky130_fd_sc_hd.tlef \
	  -rd io_dir=$(IO_DIR) -rd chip=$(C) -rd core_gds=$(OUT)/$(TOP).gds -r chip/4_gds.py
$(C)/iris_chip.png: $(C)/iris_chip.gds chip/5_picture.py
	QT_QPA_PLATFORM=offscreen $(KLAYOUT) -zz -rd gds=$< -rd lyp=$(PDK_DIR)/sky130hd.lyp -rd out=$@ -r chip/5_picture.py
view: $(C)/iris_chip.gds
	$(KLAYOUT) -l $(PDK_DIR)/sky130hd.lyp $<
