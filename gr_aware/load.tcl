proc physical_only {} {
    set result {}
    foreach master [[ord::get_db] getLibs] {
        foreach cell [$master getMasters] {
            set signal 0
            foreach pin [$cell getMTerms] {
                if {[$pin getSigType] ni {POWER GROUND}} { set signal 1 }
            }
            if {!$signal} { lappend result [$cell getName] }
        }
    }
    return $result
}

# nyuzi's rc.tcl reads CORNERS.
set ::env(CORNERS) {TC BC WC}
source $::env(MCMM_CONFIG)
set_thread_count 8
source [file join $::env(PLATFORM_DIR) util liberty_suppressions.tcl]
source [file join $::env(PLATFORM_DIR) util libraries.tcl]

# Std-cell LEF/Liberty before macros: OpenSTA takes units from the first Liberty.
read_lef $::env(TECH_LEF)
read_lef [file join $::env(PLATFORM_DIR) lef asap7sc7p5t_28_R_1x_220121a.lef]
read_lef [file join $::env(PLATFORM_DIR) lef asap7sc7p5t_28_L_1x_220121a.lef]
read_lef [file join $::env(PLATFORM_DIR) lef asap7sc7p5t_28_SL_1x_220121a.lef]
foreach lef [split $::env(ADDITIONAL_LEFS) :] { read_lef $lef }
foreach corner {TC BC WC} {
    foreach lib $corner_libs($corner) { read_liberty $lib }
}
foreach lib [split $::env(ADDITIONAL_LIBS) :] { read_liberty $lib }

read_def $::env(INPUT_DEF)

# Scenes: scan testcases list six in mcmm_scenes, functional ones use the corners.
set scenes {TC BC WC}
if {[info exists mcmm_scenes]} { set scenes $mcmm_scenes }
foreach scene $scenes {
    set corner $scene
    if {[info exists scenario_corner($scene)]} { set corner $scenario_corner($scene) }
    set mode $scenario_mode($scene)
    read_sdc -mode $mode $scenario_sdc($scene)
    set_mode $mode
    foreach clk [all_clocks] {
        if {![get_property $clk is_virtual]} { set_propagated_clock $clk }
    }
    define_scene $scene -mode $mode -liberty [concat $corner_libs($corner) [split $::env(ADDITIONAL_LIBS) :]]
}
set_scene TC
source $mcmm_rc_file

set_dont_use {*x1p*_ASAP7* *xp*_ASAP7* SDF* ICG*}
set_dont_use {DFF* SDF*}

# protect_clocks (RUN_RESIZER=1): clock nets and clock drivers dont_touch,
# clock cells FIRM; register/macro sinks stay touchable so their data pins
# can take buffers.
set clock_insts [dict create]
set clock_drivers [dict create]
foreach net [[ord::get_db_block] getNets] {
    if {[$net getSigType] ne "CLOCK"} { continue }
    $net setDoNotTouch true
    foreach pin [$net getITerms] {
        set inst [$pin getInst]
        dict set clock_insts [$inst getName] $inst
        if {[[$pin getMTerm] getIoType] ne "INPUT"} {
            dict set clock_drivers [$inst getName] 1
        }
    }
}
dict for {name inst} $clock_insts {
    $inst setPlacementStatus FIRM
    set master [[$inst getMaster] getName]
    if {![dict exists $clock_drivers $name]
        && ([string match DFF* $master] || [string match SDF* $master]
            || [[$inst getMaster] isBlock])} {
        $inst setDoNotTouch false
    } else {
        $inst setDoNotTouch true
    }
}
# A dont_touch clock cell (e.g. clock gate) cannot take a buffer at its data
# inputs, so the nets feeding those inputs are left alone.
dict for {name inst} $clock_insts {
    if {![$inst isDoNotTouch]} { continue }
    foreach pin [$inst getITerms] {
        set net [$pin getNet]
        if {$net eq "NULL" || [$net getSigType] in {CLOCK POWER GROUND}} { continue }
        if {[[$pin getMTerm] getIoType] eq "INPUT"} { $net setDoNotTouch true }
    }
}

# Same GR settings as evaluator/internal/evaluation.tcl (route phase) and run.py.
proc gr_setup {} {
    set_routing_layers -signal M2-M7 -clock M4-M7
    set_global_routing_layer_adjustment * 0.25
    set_global_routing_random -seed 42
}

# In-tool timing under the current parasitics, to compare with evaluator summary.csv.
proc report_scenes {tag} {
    foreach scene $::scenes {
        puts "TOOLTIMING $tag $scene setup_wns [sta::worst_slack -scene $scene -max]\
 setup_tns [sta::total_negative_slack -scene $scene -max]\
 hold_wns [sta::worst_slack -scene $scene -min]\
 hold_tns [sta::total_negative_slack -scene $scene -min]"
    }
}

proc write_outputs {} {
    check_placement -verbose
    write_def $::env(OUTPUT_DEF)
    # global_route adds a GCELLGRID to the block; the input DEF has none and the
    # legality check counts it as changed fixed data, so drop those lines.
    set fh [open $::env(OUTPUT_DEF)]
    set lines [split [read $fh] "\n"]
    close $fh
    set fh [open $::env(OUTPUT_DEF) w]
    puts -nonewline $fh [join [lsearch -all -inline -not -glob $lines "GCELLGRID *"] "\n"]
    close $fh
    write_verilog -remove_cells [physical_only] $::env(OUTPUT_VERILOG)
}
