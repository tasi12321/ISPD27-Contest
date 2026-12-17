"""Recompute archived numerical scores only. No design or runtime certification."""
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
EVAL = HERE.parents[1] / "evaluator"
sys.path.insert(0, str(EVAL))
from score import calculate, read_summary


def load(path):
    return json.loads(path.read_text())


def check(row):
    name = row["run"]
    design = row["design"]
    folder = HERE / design / name
    ref = EVAL / "reference_results" / design
    report = load(folder / "score.json")
    record = load(folder / "legality.json")
    opt = load(folder / "optimization_summary.json")
    timed = record["runtime_measured"]
    expected = "design_and_runtime_checks_passed" if timed else "unverified_dummy"
    if not record["passed"] or row["eligibility"] != expected or report["eligibility"] != expected:
        raise ValueError(f"{name}: inconsistent status")
    files = dict(baseline=ref/"baseline.csv", candidate=folder/"summary.csv",
                 reference=ref/"resizer.csv", config=EVAL/"config/scoring_config.json",
                 runtimes=folder/"runtimes.json" if timed else HERE/"aes/zero_penalty.json")
    for key, path in files.items():
        if sha256(path.read_bytes()).hexdigest() != report["inputs"][key]["sha256"]:
            raise ValueError(f"{name}: input hash mismatch for {path}")
    for filename in ["summary.csv"] + (["runtime_validation.json"] if timed else []):
        if sha256((folder/filename).read_bytes()).hexdigest() != record["files_sha256"][filename]:
            raise ValueError(f"{name}: validation hash mismatch for {filename}")
    runtimes = load(files["runtimes"])
    if timed:
        measured = load(folder/"runtime_validation.json")
        if not measured["passed"] or any(measured[k] != runtimes[k] for k in ("tool_s", "flow_s")):
            raise ValueError(f"{name}: inconsistent timing")
    for key in ("tool_s", "flow_s", "peak_mib", "buffers", "best_step"):
        value = (runtimes[key] if timed else "") if key.endswith("_s") else opt.get(key, "")
        if row[key] != str(value):
            raise ValueError(f"{name}: incorrect summary value for {key}")
    data = [read_summary(files[k]) for k in ("baseline", "candidate", "reference")]
    if any(identity != (design, report["configuration"]) for identity, _ in data):
        raise ValueError(f"{name}: mismatched design or configuration")
    score = calculate(*(scenes for _, scenes in data), load(files["config"]), runtimes)
    for value in (report["score"], float(row["score"])):
        if not math.isclose(score["score"], value, abs_tol=1e-12, rel_tol=1e-12):
            raise ValueError(f"{name}: score mismatch")
    print(f"{name:18} {expected:34} {score['score']:.9f}")


if __name__ == "__main__":
    with (HERE/"summary.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    folders = {HERE/r["design"]/r["run"] for r in rows}
    if not rows or len(rows) != len(folders) or folders != {p.parent for p in HERE.glob("*/*/score.json")}:
        raise ValueError("Missing or duplicate run in summary.csv")
    for row in rows:
        check(row)
    print(f"{len(rows)} numerical scores verified")
