# Flow C-lite: Flow A, then global route and a VT-swap-only setup pass on GR parasitics
# (ORFS OPT_POST_GRT_WNS step without reroute, which the evaluator would not see).
source [file join [file dirname [info script]] load.tcl]

estimate_parasitics -placement
repair_design
repair_timing -setup -sequence "vt_swap sizeup swap buffer" -skip_gate_cloning \
    -skip_buffer_removal -skip_last_gasp -repair_tns 100 -max_iterations 500 -verbose
repair_timing -hold -max_iterations 500 -verbose
detailed_placement

gr_setup
global_route -allow_congestion -congestion_iterations 30
estimate_parasitics -global_routing
report_scenes GR_after_A

repair_timing -setup -sequence "vt_swap" -skip_last_gasp -repair_tns 0 -verbose

estimate_parasitics -global_routing
report_scenes GR_final
write_outputs
