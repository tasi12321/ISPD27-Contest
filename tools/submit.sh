#!/usr/bin/env bash
# 在 container 內執行：跑 run.sh + 官方評估，再算分。
# 用法：bash tools/submit.sh <benchmark> <輸出目錄> <run.sh>
# 例如：bash tools/submit.sh aes runs/sb-aes solution_baseline/run.sh
#       bash tools/submit.sh aes/scan runs/sb-aes_scan solution_baseline/run.sh
# 輸出目錄不能已存在。結果：<輸出目錄>/evaluation/{summary.csv,legality.json,score.json}
set -e
unset OPENROAD_EXE
export PATH=/install/OpenROAD/bin:$PATH
cd /home/haoyu/ISPD2027/ISPD27-Contest

python3 evaluator/run_submission.py $1 $2 -- bash $3

python3 evaluator/score.py \
  --baseline evaluator/reference_results/$1/baseline.csv \
  --candidate $2/evaluation/summary.csv \
  --reference evaluator/reference_results/$1/resizer.csv \
  --runtimes $2/evaluation/runtimes.json \
  --output $2/evaluation/score.json
