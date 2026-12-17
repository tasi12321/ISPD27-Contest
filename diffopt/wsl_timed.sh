#!/usr/bin/env bash
# WSL2 GPU run for the local cu118 venv and the public contest image.
set -euo pipefail
cd "$(dirname "$0")/.."
name=${1:-steiner_timed}
bench=${2:-aes}
mode=${3:-auto}
precision=${4:-fp64}
case "$precision" in fp32|fp64) ;; *) echo "Expected fp32 or fp64" >&2; exit 2 ;; esac
case "$bench/$mode" in
    aes/auto|aes/crpr|aes/compact|jpeg/auto|jpeg/compact) ;;
    *) echo "Use aes [auto|crpr|compact] or jpeg [auto|compact]" >&2; exit 2 ;;
esac
if [[ ! $name =~ ^[A-Za-z0-9_-]+$ || -e runs/diffopt/$name ]]; then
    echo 'Supply a new run name under runs/diffopt.' >&2
    exit 2
fi
venv=runs/diffopt/cu118
base=$("$venv/bin/python" -c 'import sys; print(sys.base_prefix)')
if [[ ! -c /dev/dxg || ! -e /usr/lib/wsl/lib/libcuda.so.1 || ! -d $base/include || $base == / ]]; then
    echo 'Requires WSL2 CUDA and the base Python environment with development headers.' >&2
    exit 2
fi
docker run --rm --network none --user "$(id -u):$(id -g)" \
    -e DIFF_FUSED_LUT="${DIFF_FUSED_LUT:-0}" --device /dev/dxg -v /usr/lib/wsl:/usr/lib/wsl:ro -v "$base:$base:ro" \
    -v "$PWD:/work:ro" -v "$PWD/runs/diffopt:/work/runs/diffopt" \
    -w /work --entrypoint /bin/bash udxs/ispd27:v2 -ec '
    export PATH=/opt/oss-cad-suite/bin:/install/OpenROAD/bin:/opt/miniconda3/bin:$PATH
    export YOSYS_EXE=/opt/oss-cad-suite/bin/yosys
    unset OPENROAD_EXE
    export HOME=/tmp TRITON_LIBCUDA_PATH=/usr/lib/wsl/lib
    export LD_LIBRARY_PATH=/usr/lib/wsl/lib:$LD_LIBRARY_PATH
    export DIFF_PYTHON=/work/runs/diffopt/cu118/bin/python
    export DIFF_PRECISION="$4" DIFF_STA_MODE="$3" DIFF_DEVICE=cuda DIFF_AES_METHOD=steiner PYTHONUNBUFFERED=1
    run="runs/diffopt/$1"
    ref=evaluator/reference_results/$2
    python3 evaluator/run_submission.py "$2" "$run" -- bash diffopt/run.sh
    python3 evaluator/score.py --baseline "$ref/baseline.csv" --reference "$ref/resizer.csv" \
        --candidate "$run/evaluation/summary.csv" --runtimes "$run/evaluation/runtimes.json" \
        --output "$run/evaluation/score.json"
    ' bash "$name" "$bench" "$mode" "$precision"
