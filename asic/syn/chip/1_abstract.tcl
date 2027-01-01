# Chip with pads, step 1: turn the finished core into one block (LEF) and list its pins and power stripes
source [file dirname [info script]]/../openroad/common.tcl
load_stage [env_or CORE_ODB 5_final.odb]
file mkdir $BUILD/chip
write_abstract_lef $BUILD/chip/core.lef

set block [ord::get_db_block]
set f [open $BUILD/chip/core.txt w]
set d [$block getDieArea]
set u [expr {double([$block getDefUnits])}]
puts $f "die [expr {[$d xMax]/$u}] [expr {[$d yMax]/$u}]"
foreach t [$block getBTerms] {
    if {[$t getSigType] in {POWER GROUND}} continue
    set b [$t getBBox]
    puts $f "pin [$t getName] [$t getIoType] [expr {([$b xMin]+[$b xMax])/2/$u}] [expr {([$b yMin]+[$b yMax])/2/$u}]"
}
foreach n [$block getNets] {
    if {!([$n getSigType] in {POWER GROUND})} continue
    foreach w [$n getSWires] { foreach s [$w getWires] {
        if {[$s isVia]} continue
        set l [[$s getTechLayer] getName]
        if {$l in {met4 met5}} { puts $f "stripe [$n getSigType] $l [expr {[$s xMin]/$u}] [expr {[$s yMin]/$u}] [expr {[$s xMax]/$u}] [expr {[$s yMax]/$u}]" }
    }}
}
close $f
