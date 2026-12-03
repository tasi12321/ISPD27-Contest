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

docker run -it --rm --user 1000:1000 \
    -e DISPLAY=:0 -v /tmp/.X11-unix:/tmp/.X11-unix \
    -v /home/haoyu/ISPD2027/ISPD27-Contest:/home/haoyu/ISPD2027/ISPD27-Contest \
    -w /home/haoyu/ISPD2027/ISPD27-Contest \
    udxs/ispd27:v2
