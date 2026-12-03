# 步驟 1：產生 benchmarks/halfadder 的 post-CTS input.def
# 在容器裡執行：openroad -exit tools/halfadder/gen_halfadder.tcl
# 之後再跑 tools/halfadder/gen_halfadder_v.tcl 產生 input.v

set ::env(PLATFORM_DIR) platform/asap7
source platform/asap7/util/libraries.tcl

read_lef platform/asap7/lef/asap7_tech_1x_201209.lef
read_lef platform/asap7/lef/asap7sc7p5t_28_R_1x_220121a.lef
read_lef platform/asap7/lef/asap7sc7p5t_28_L_1x_220121a.lef
read_lef platform/asap7/lef/asap7sc7p5t_28_SL_1x_220121a.lef
foreach lib $corner_libs(TC) { read_liberty $lib }

read_verilog tools/halfadder/halfadder_pre.v
link_design halfadder
read_sdc benchmarks/halfadder/sdc/TC.sdc
source platform/asap7/util/setRC.tcl

# Floorplan：core 3 列 x 53 site（2.862 x 0.81um），utilization 約 75%，四周留 1.08um
initialize_floorplan -site asap7sc7p5t \
    -die_area {0 0 5.022 2.97} -core_area {1.08 1.08 3.942 1.89}
# Tracks 抄自 ORFS platforms/asap7/openRoad/make_tracks.tcl
make_tracks Pad -x_offset 0.116 -x_pitch 0.080 -y_offset 0.116 -y_pitch 0.080
make_tracks M9 -x_offset 0.116 -x_pitch 0.080 -y_offset 0.116 -y_pitch 0.080
make_tracks M8 -x_offset 0.116 -x_pitch 0.080 -y_offset 0.116 -y_pitch 0.080
make_tracks M7 -x_offset 0.016 -x_pitch 0.064 -y_offset 0.016 -y_pitch 0.064
make_tracks M6 -x_offset 0.012 -x_pitch 0.048 -y_offset 0.016 -y_pitch 0.064
make_tracks M5 -x_offset 0.012 -x_pitch 0.048 -y_offset 0.012 -y_pitch 0.048
make_tracks M4 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.012 -y_pitch 0.048
make_tracks M3 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.009 -y_pitch 0.036
make_tracks M2 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.045 -y_pitch 0.270
make_tracks M2 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.081 -y_pitch 0.270
make_tracks M2 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.117 -y_pitch 0.270
make_tracks M2 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.153 -y_pitch 0.270
make_tracks M2 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.189 -y_pitch 0.270
make_tracks M2 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.225 -y_pitch 0.270
make_tracks M2 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.270 -y_pitch 0.270
make_tracks M1 -x_offset 0.009 -x_pitch 0.036 -y_offset 0.009 -y_pitch 0.036
place_pins -hor_layers M4 -ver_layers M5

# Tapcell（含每列兩端的 endcap）
tapcell -distance 25 -tapcell_master TAPCELL_ASAP7_75t_R -endcap_master TAPCELL_ASAP7_75t_R

# PDN：同 ORFS asap7 grid_strategy-M1-M2-M5-M6.tcl，只有 M6 offset 從 0.513 改成 0.1（core 太矮放不下）
add_global_connection -net VDD -pin_pattern {^VDD$} -power
add_global_connection -net VSS -pin_pattern {^VSS$} -ground
global_connect
set_voltage_domain -power VDD -ground VSS
define_pdn_grid -name top -pins M6
add_pdn_stripe -grid top -layer M1 -width 0.018 -followpins
add_pdn_stripe -grid top -layer M2 -width 0.018 -followpins
add_pdn_stripe -grid top -layer M5 -width 0.12 -spacing 0.072 -pitch 5.4 -offset 0.300
add_pdn_stripe -grid top -layer M6 -width 0.288 -spacing 0.096 -pitch 5.4 -offset 0.1
add_pdn_connect -grid top -layers {M1 M2}
add_pdn_connect -grid top -layers {M2 M5}
add_pdn_connect -grid top -layers {M5 M6}
pdngen

# Placement
global_placement -density 0.95
detailed_placement

# CTS
clock_tree_synthesis -root_buf BUFx4_ASAP7_75t_R -buf_list BUFx4_ASAP7_75t_R
set_propagated_clock [all_clocks]
detailed_placement
check_placement -verbose

estimate_parasitics -placement
report_clock_skew
report_checks -path_delay max -format full_clock_expanded
report_checks -path_delay min -format full_clock_expanded
report_wns
report_tns

write_def benchmarks/halfadder/input.def
