#!/usr/bin/env bash
# 進入 udxs/ispd27:v2 容器（互動 shell），並掛上 X11 以便開 GUI（WSLg）。
# 進去後先執行：unset OPENROAD_EXE
# 測試 X11：xeyes
# 開 OpenROAD GUI：openroad -gui，然後在下方 Tcl console 打：
#
#   read_lef platform/asap7/lef/asap7_tech_1x_201209.lef
#   read_lef platform/asap7/lef/asap7sc7p5t_28_R_1x_220121a.lef
#   read_lef platform/asap7/lef/asap7sc7p5t_28_L_1x_220121a.lef
#   read_lef platform/asap7/lef/asap7sc7p5t_28_SL_1x_220121a.lef
#   read_def benchmarks/halfadder/input.def
#
# 看 halfadder 的 timing（TC，用 placement 估 RC，非官方數字）：
# 重開 openroad -gui，lib 要在 read_def 之前讀
#
#   suppress_message STA 1212
#   read_lef platform/asap7/lef/asap7_tech_1x_201209.lef
#   read_lef platform/asap7/lef/asap7sc7p5t_28_R_1x_220121a.lef
#   read_lef platform/asap7/lef/asap7sc7p5t_28_L_1x_220121a.lef
#   read_lef platform/asap7/lef/asap7sc7p5t_28_SL_1x_220121a.lef
#   read_liberty platform/asap7/lib/NLDM/asap7sc7p5t_INVBUF_RVT_TT_nldm_220122.lib.gz
#   read_liberty platform/asap7/lib/NLDM/asap7sc7p5t_SEQ_RVT_TT_nldm_220123.lib
#   read_liberty platform/asap7/lib/NLDM/asap7sc7p5t_SIMPLE_RVT_TT_nldm_211120.lib.gz
#   read_def benchmarks/halfadder/input.def
#   read_sdc benchmarks/halfadder/sdc/TC.sdc
#   set_propagated_clock clk
#   source platform/asap7/util/setRC.tcl
#   estimate_parasitics -placement
#
# 然後選單 Windows → Timing Report → Update（Setup / Hold 分頁，點路徑會 highlight）
# 或在 console：report_checks -path_delay max / report_checks -path_delay min
# 換 corner：BC 把 TT 換成 FF、用 BC.sdc；WC 把 TT 換成 SS、用 WC.sdc

docker run -it --rm --user 1000:1000 \
    -e DISPLAY=:0 -v /tmp/.X11-unix:/tmp/.X11-unix \
    -v /home/haoyu/ISPD2027/ISPD27-Contest:/home/haoyu/ISPD2027/ISPD27-Contest \
    -w /home/haoyu/ISPD2027/ISPD27-Contest \
    udxs/ispd27:v2
