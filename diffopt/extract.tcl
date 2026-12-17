# Run from the repository root with DIFF_BENCH and DIFF_OUT set.
set bench [file normalize benchmarks/$::env(DIFF_BENCH)]

set ::env(MCMM_CONFIG) $bench/mcmm.tcl
set ::env(INPUT_DEF) $bench/input.def
set ::env(PLATFORM_DIR) [file normalize platform/asap7]
set ::env(TECH_LEF) $::env(PLATFORM_DIR)/lef/asap7_tech_1x_201209.lef
set ::env(ADDITIONAL_LEFS) ""
set ::env(ADDITIONAL_LIBS) ""
if {$::env(DIFF_BENCH) eq "nyuzi"} {
    set ::env(ADDITIONAL_LEFS) [join [lsort [glob $bench/macros/lef/*.lef]] :]
    set ::env(ADDITIONAL_LIBS) [join [lsort [glob $bench/macros/lib/*.lib]] :]
}
source gr_aware/load.tcl
# A benchmark RC script may reuse the global Tcl variable out.
set out [file normalize $::env(DIFF_OUT)]
file mkdir $out

set block [ord::get_db_block]
set fp [open $out/masters.tsv w]
foreach lib [[ord::get_db] getLibs] {
    foreach m [$lib getMasters] {
        puts $fp "[$m getName]\t[$m getWidth]\t[$m getHeight]"
    }
}
close $fp
set fp [open $out/cells.tsv w]
set pins [open $out/pins.tsv w]
foreach inst [$block getInsts] {
    set name [$inst getName]
    set box [$inst getBBox]
    set fixed [expr {[$inst isDoNotTouch] || [$inst getPlacementStatus] ne "PLACED"}]
    puts $fp [join [list $name [[$inst getMaster] getName] [$box xMin] [$box yMin] [$box xMax] [$box yMax] [$inst getOrient] $fixed] "\t"]
    foreach pin [$inst getITerms] {
        set net [$pin getNet]
        if {$net eq "NULL" || [$net getSigType] in {POWER GROUND}} { continue }
        set term [$pin getMTerm]
        puts $pins [join [list $name [$term getName] [$term getIoType] [$net getName]] "\t"]
    }
}
close $fp
close $pins
set fp [open $out/core.tsv w]
set core [$block getCoreArea]
puts $fp "[$core xMin]\t[$core yMin]\t[$core xMax]\t[$core yMax]"
close $fp
if {$::env(DIFF_BENCH) eq "nyuzi"} {
    puts "Nyuzi graph export complete. No routing or STA tables generated."
    exit 0
}
gr_setup
global_route -allow_congestion -congestion_iterations 30
estimate_parasitics -global_routing -spef_file $out/parasitics.spef
report_scenes initial
foreach scene $scenes {
    foreach delay {max min} {
        report_checks -scenes $scene -path_delay $delay -group_path_count 1000 \
            -endpoint_path_count 16 -format json -fields {slew capacitance input_pin} \
            > $out/${scene}_${delay}.json
    }
}
if {$::env(DIFF_BENCH) in {aes jpeg}} {
    source [file join [file dirname [info script]] reference.tcl]
}
