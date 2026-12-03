# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repository is

The public kit for the ISPD 2027 contest **MCMM Post-CTS Buffering and Sizing**: benchmarks, the ASAP7 platform, and the official evaluator/scorer. A contestant's tool (not in this repo) reads a legalized post-CTS DEF/Verilog and writes an optimized DEF/Verilog that improves setup/hold timing across multiple corners (and scan modes) without breaking legality. Full rules and scoring formulas are in `ISPD27-Contest-Description.pdf`; `evaluator/README.md` and `benchmarks/README.md` are the detailed references.

Runtime environment: the evaluator needs `openroad` and `kepler-formal` on PATH (or `OPENROAD_EXE` / `KEPLER_FORMAL_EXE`). The intended environment is the Docker image `udxs/ispd27:v2` (see `docker/`), which pins OpenROAD commit `8443f6f`.

## Commands

Benchmarks: `aes`, `jpeg`, `coralnpu`, `nyuzi`, `aes/scan`, `jpeg/scan`. Everything except unscanned `aes`/`jpeg` ships gzipped and must be unpacked first (the scripts refuse otherwise; unpacked copies are gitignored):

```bash
gunzip -k benchmarks/nyuzi/input.def.gz benchmarks/nyuzi/input.v.gz
```

Run a submitted tool, time it, and evaluate (output dir must not exist — no script ever overwrites):

```bash
python3 evaluator/run_submission.py aes /tmp/aes-run -- bash /path/to/run.sh
```

The tool is invoked as `run.sh <input_dir> <platform_dir> <output_dir> <top_module>` and must write `<output_dir>/<bench>.def` and `.v`, where `<bench>` is the benchmark path with `/` → `_` (e.g. `jpeg_scan`), **not** the top-module name. Env vars `INPUT_DEF`, `INPUT_VERILOG`, `OUTPUT_DEF`, `OUTPUT_VERILOG`, `BENCHMARK_DIR`, `MCMM_CONFIG`, `PLATFORM_DIR`, `TECH_LEF`, `ADDITIONAL_LEFS`, `ADDITIONAL_LIBS` (`:`-separated) are also set. Tool runtime limit: 7 hours. Unchanged baseline submissions are rejected.

Score a run:

```bash
python3 evaluator/score.py \
  --baseline evaluator/reference_results/aes/baseline.csv \
  --candidate /tmp/aes-run/evaluation/summary.csv \
  --reference evaluator/reference_results/aes/resizer.csv \
  --runtimes /tmp/aes-run/evaluation/runtimes.json \
  --output /tmp/aes-run/evaluation/score.json
# add --allow-unverified for an experimental score without legality/runtime certification
```

Evaluate an existing DEF/Verilog pair without running/timing a tool (omit `--def/--verilog` to evaluate the unoptimized baseline "R0"):

```bash
bash evaluator/eval.sh aes /tmp/aes-eval --def out.def --verilog out.v
```

Evaluator unit tests (stdlib `unittest`, no OpenROAD needed):

```bash
python3 -B -m unittest discover -s evaluator/tests -v
python3 -B -m unittest discover -s evaluator/tests -p test_score.py -v          # one file
python3 -B -m unittest discover -s evaluator/tests -k ScoreTests.test_name -v  # one test
```

## Evaluator architecture

Pipeline for `eval.sh` (and the evaluation half of `run_submission.py`):

1. `eval.sh` → `internal/run.py`: resolves the benchmark from `benchmarks/<bench>/benchmark.json`, then builds a **fixed** environment (cores, routing layers/seed, scenes, etc.). Inherited env overrides are deliberately discarded — official settings live in `run.py`, not in `core_run.sh` defaults.
2. `internal/core_run.sh`: runs `internal/evaluation.tcl` in OpenROAD several times with different `PHASE` values (`baseline_snapshot`, `verilog_check`, `full`, later `timing`), bracketed by `internal/audit.py config|finish` (input digests, formal equivalence via kepler-formal), then `internal/refresh_timing.py` re-times from a fresh SPEF reload.
3. `run.py` then runs `check_spef.py`, `metrics.py` (builds `summary.csv`: WNS/TNS in ns, slew sums in ps, ERC, overflow, displacement), and `legality.finalize` (writes `legality.json`), then `EVALUATION_COMPLETE`.
4. `score.py` normalizes candidate metrics against `baseline.csv` (setup/power/ERC) and `resizer.csv` (displacement) plus `runtimes.json`, using weights/tolerances in `evaluator/config/scoring_config.json` (currently provisional dummy weights; scan scenes `*_test` carry hold weight only).

`internal/legality.py` encodes the contest transformation policy (also exercised by `tests/test_legality.py`): fixed die/IO/PDN/blockages, untouched clock tree and clock sinks, legal on-site non-overlapping placement, DEF/Verilog consistency, polarity-preserving data-path buffer/inverter add/remove/replace, other cells only resized to approved equivalents (`third_party/displacement/asap7_equivalent_cell_list.csv`) or equivalent-pin swaps.

## Benchmark/timing details that bite

- MCMM: each benchmark's `mcmm.tcl` defines scenes (BC/TC/WC; scan testcases add `BC_test/TC_test/WC_test`) with per-scene SDCs in `sdc/`. `nyuzi` has a non-unit cap scale via its own `rc.tcl`.
- Library read order matters: read `platform/asap7` standard-cell libs **before** macro libs (`macros/lib/*.lib`). OpenSTA takes units from the first Liberty read; reversing the order makes SDC values (ps/fF) be interpreted as ns/pF. Macro libs intentionally use ns/pF and 20/80 slew thresholds.
- Hold exclusions are encoded in the SDCs (`set_false_path -hold`); the SDCs are used exactly as released.
- `input.scandef.gz` and `scan_enable_pins.txt.gz` are for contestants' tools; the evaluator does not read them.
