#!/usr/bin/env bash
# 在 container 內執行：對 runs/ha-sweep/ 每一組跑官方 eval.sh（同時 6 組，已跑過的跳過）。
unset OPENROAD_EXE
export PATH=/install/OpenROAD/bin:$PATH
cd /home/haoyu/ISPD2027/ISPD27-Contest
ls runs/ha-sweep | xargs -P 6 -I{} sh -c \
  '[ -e runs/ha-sweep/{}/eval ] || { bash evaluator/eval.sh halfadder runs/ha-sweep/{}/eval --def runs/ha-sweep/{}/halfadder.def --verilog runs/ha-sweep/{}/halfadder.v > runs/ha-sweep/{}/eval.log 2>&1; echo "{} exit=$?"; }'
