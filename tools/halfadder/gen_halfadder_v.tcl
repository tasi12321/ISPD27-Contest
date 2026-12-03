# 步驟 2：從 input.def 讀回來寫 input.v（和評估器一樣：沒有 VDD/VSS port、去掉 TAPCELL）
# 在容器裡執行：openroad -exit tools/halfadder/gen_halfadder_v.tcl

read_lef platform/asap7/lef/asap7_tech_1x_201209.lef
read_lef platform/asap7/lef/asap7sc7p5t_28_R_1x_220121a.lef
read_def benchmarks/halfadder/input.def
write_verilog -remove_cells {TAPCELL_ASAP7_75t_R} benchmarks/halfadder/input.v
