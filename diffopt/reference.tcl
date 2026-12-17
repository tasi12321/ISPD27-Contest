# Export propagated clock boundaries and independent validation data in ps.
# Path tags in the contest's OpenSTA build start with a numeric id and scene.
foreach scene $scenes {
    set handle($scene) [sta::find_scene $scene]
    set clock_file($scene) [open $out/${scene}_clocks.tsv w]
    set data_file($scene) [open $out/${scene}_reference.tsv w]
}
set pattern */*
if {$::env(DIFF_BENCH) eq "jpeg"} { set pattern */CLK }
foreach pin [get_pins $pattern] {
    set name [get_full_name $pin]
    set is_clk [string match */CLK $name]
    if {!$is_clk && [get_property $pin direction] ne "output"} { continue }
    set vertex [lindex [$pin vertices] 0]
    foreach delay {max min} {
        foreach rf {rise fall} {
            if {$is_clk && $rf eq "fall"} { continue }
            array unset arrival
            set it [$vertex path_iterator $rf $delay]
            while {[$it has_next]} {
                set path [$it next]
                set tag [$path tag]
                set scene [lindex [split $tag] 1]
                set time [expr {1e12 * [$path arrival]}]
                if {![info exists arrival($scene)] || ($delay eq "max" ? $time > $arrival($scene) : $time < $arrival($scene))} {
                    set arrival($scene) $time
                }
            }
            $it finish
            foreach scene [array names arrival] {
                set slew [$vertex slew_scenes_string $rf [list $handle($scene)] $delay 0 7]
                if {$is_clk || [string first "(clock prop)" $tag] >= 0} {
                    set fp $clock_file($scene)
                } else {
                    set fp $data_file($scene)
                }
                puts $fp "$name\t$delay\t$rf\t$arrival($scene)\t$slew"
            }
        }
    }
}
foreach scene $scenes {
    close $clock_file($scene)
    close $data_file($scene)
    foreach delay {max min} {
        set fp [open $out/${scene}_${delay}_slack.tsv w]
        foreach path [find_timing_paths -scenes $scene -path_delay $delay -group_path_count 10000 -endpoint_path_count 1] {
            puts $fp "[get_full_name [get_property $path endpoint]]\t[expr {1e12*[$path slack]}]"
        }
        close $fp
    }
}
