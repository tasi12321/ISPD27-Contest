#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export DIFF_BENCH="${1:?usage: extract.sh halfadder|aes|jpeg|nyuzi output_dir}"
export DIFF_OUT="${2:?missing output directory}"
case "$DIFF_BENCH" in
  halfadder|aes|jpeg|nyuzi) ;;
  *) echo "Expected halfadder, aes, jpeg or nyuzi (graph only)" >&2; exit 2 ;;
esac
openroad -no_init -exit diffopt/extract.tcl
