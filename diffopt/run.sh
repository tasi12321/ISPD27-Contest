#!/usr/bin/env bash
# Local integration with evaluator/run_submission.py.
set -euo pipefail
if [[ $# != 4 ]]; then
    echo "usage: run.sh input_dir platform_dir output_dir top_module" >&2
    exit 2
fi
input=$(realpath "$1")
platform=$(realpath "$2")
output=$(realpath "$3")
cd "$(dirname "$0")/.."
extra=()
case "$4" in
    halfadder) bench=halfadder; module=diffopt.optimize ;;
    aes_cipher_top|jpeg_encoder)
        bench=aes
        if [[ $4 == jpeg_encoder ]]; then
            bench=jpeg
            DIFF_AES_METHOD=${DIFF_AES_METHOD:-steiner}
            [[ $DIFF_AES_METHOD == steiner ]] || { echo "JPEG requires steiner" >&2; exit 2; }
        fi
        case "${DIFF_AES_METHOD:-vt}" in
            vt) module=diffopt.aes_trial ;;
            adam|joint|position|move|move2d|steiner) module=diffopt.aes_adam ;;
            *) echo "DIFF_AES_METHOD must be vt, adam, joint, position, move, move2d or steiner" >&2; exit 2 ;;
        esac
        extra=(--device "${DIFF_DEVICE:-cpu}")
        if [[ $module == diffopt.aes_adam ]]; then
            extra+=(--precision "${DIFF_PRECISION:-fp64}" --sta-mode "${DIFF_STA_MODE:-auto}")
        fi
        if [[ ${DIFF_AES_METHOD:-vt} == steiner ]]; then
            extra+=(--steiner --design "$bench")
            if [[ ${DIFF_FUSED_LUT:-0} == 1 ]]; then extra+=(--fused-lut); fi
        elif [[ ${DIFF_AES_METHOD:-vt} == move2d ]]; then
            extra+=(--move-2d)
        elif [[ ${DIFF_AES_METHOD:-vt} == move ]]; then
            extra+=(--move)
        elif [[ ${DIFF_AES_METHOD:-vt} == position ]]; then
            extra+=(--position)
        elif [[ ${DIFF_AES_METHOD:-vt} == joint ]]; then
            extra+=(--joint-buffers)
        elif [[ $module == diffopt.aes_adam && ${DIFF_REPAIR_HOLD:-0} == 1 ]]; then
            extra+=(--repair-hold)
        fi
        ;;
    *) echo "Unsupported top module $4" >&2; exit 2 ;;
esac
if [[ "$input" != "$PWD/benchmarks/$bench" || "$platform" != "$PWD/platform/asap7" ]]; then
    echo "Only the in-repository benchmarks and ASAP7 are supported" >&2
    exit 2
fi
work=$(mktemp -d "$output/diffopt.XXXXXX")
bash diffopt/extract.sh "$bench" "$work/export"
"${DIFF_PYTHON:-python3}" -m "$module" "$work/export" "$work/result" "${extra[@]}"
cp "$work/result/$bench.def" "$work/result/$bench.v" "$output/"
