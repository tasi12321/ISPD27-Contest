#!/bin/bash
# run.sh <input_dir> <platform_dir> <output_dir> <top_module>
# Paths come from the env vars set by evaluator/run_submission.py.
openroad -exit "$(dirname "$0")/resizer.tcl"
