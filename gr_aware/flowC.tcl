# Flow C: Flow A, then global route and a second optimization on GR parasitics.
source [file join [file dirname [info script]] load.tcl]

estimate_parasitics -placement
repair_design
repair_timing -setup -sequence "vt_swap sizeup swap buffer" -skip_gate_cloning \
    -skip_buffer_removal -skip_last_gasp -repair_tns 100 -max_iterations 500 -verbose
repair_timing -hold -max_iterations 500 -verbose
detailed_placement
report_scenes PL_after_A

gr_setup
global_route -allow_congestion -congestion_iterations 30
estimate_parasitics -global_routing
report_scenes GR_after_A

repair_design
global_route -start_incremental -allow_congestion
detailed_placement
global_route -end_incremental -allow_congestion

estimate_parasitics -global_routing
repair_timing -setup -sequence "vt_swap sizeup swap buffer" -skip_gate_cloning \
    -skip_buffer_removal -skip_last_gasp -repair_tns 100 -max_iterations 500 -verbose
repair_timing -hold -max_iterations 500 -verbose
global_route -start_incremental -allow_congestion
detailed_placement
global_route -end_incremental -allow_congestion

estimate_parasitics -global_routing
report_scenes GR_final
write_outputs
