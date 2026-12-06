# Flow A' (control): Flow A run twice, placement RC only.
source [file join [file dirname [info script]] load.tcl]

estimate_parasitics -placement
repair_design
repair_timing -setup -sequence "vt_swap sizeup swap buffer" -skip_gate_cloning \
    -skip_buffer_removal -skip_last_gasp -repair_tns 100 -max_iterations 500 -verbose
repair_timing -hold -max_iterations 500 -verbose
detailed_placement

estimate_parasitics -placement
repair_design
repair_timing -setup -sequence "vt_swap sizeup swap buffer" -skip_gate_cloning \
    -skip_buffer_removal -skip_last_gasp -repair_tns 100 -max_iterations 500 -verbose
repair_timing -hold -max_iterations 500 -verbose
detailed_placement

report_scenes PL_final
write_outputs
