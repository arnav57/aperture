# Chip with pads, step 3: place the ring and the core, route the 28 pad wires
source [file dirname [info script]]/../openroad/common.tcl
set C $BUILD/chip
read_lef $PDK/lef/sky130_fd_sc_hd.tlef
read_lef $C/core.lef
read_lef [env_or IO_DIR pdk/io]/lef/sky130_ef_io.lef
read_verilog $C/iris_chip.v
link_design iris_chip
initialize_floorplan -die_area {0 0 2600 2600} -core_area {260 260 2340 2340} -site unithd
source $PDK/make_tracks.tcl

set block [ord::get_db_block]
proc dbu {um} { return [expr {round($um * [[ord::get_db_block] getDefUnits])}] }
proc put {name master x y orient} {
    global block
    set i [$block findInst $name]
    if {$i eq "NULL"} { set i [odb::dbInst_create $block [[ord::get_db] findMaster $master] $name] }
    $i setOrient $orient
    $i setLocation [dbu $x] [dbu $y]
    $i setPlacementStatus FIRM
}
proc keepout {layer x1 y1 x2 y2} {
    odb::dbObstruction_create $::block [[ord::get_db_tech] findLayer $layer] [dbu $x1] [dbu $y1] [dbu $x2] [dbu $y2]
}
source $C/place.tcl
place_io_terminals p_*/PAD

set_routing_layers -signal met1-met3           ;# met4 and met5 are for the power rings
global_route -guide_file $C/route.guide -congestion_iterations 30
detailed_route -output_drc $C/route_drc.rpt -verbose 1
write_def $C/iris_chip.def
write_db $C/iris_chip.odb
