"""Independent comparison against the fixed-pin subset of the existing sweep."""
import argparse
import csv
import itertools
import json
from pathlib import Path
import statistics
import torch
from .circuit import ROOT
from .optimize import Objective
from .timing import Model, CORNERS


def sweep_name(masters):
    return "__".join(m.replace("_ASAP7_75t_", "_") + "_s0" for m in masters)


def compare(model, selection):
    with (ROOT / "tools/halfadder/best/ranking.csv").open() as f:
        reference = {r["name"]: r for r in csv.DictReader(f)
                     if r["name"].count("_s0") == 2 and r["legal"] == "True"}
    objective = Objective(model)
    losses = {}
    errors = {"setup": [], "hold": []}
    for ids in itertools.product(*(range(len(options)) for options in model.options.values())):
        masters = [options[i] for options, i in zip(model.options.values(), ids)]
        name = sweep_name(masters)
        p = torch.eye(model.shape[1], dtype=torch.float64)[list(ids)]
        losses[name] = float(objective(p))
        metrics = model.metrics(p)
        for i, corner in enumerate(CORNERS):
            for j, key in enumerate(errors):
                ref = float(reference[name][f"{corner}_{key}_wns_ps"])
                errors[key].append(abs(float(metrics[i, j, 0]) - ref))
    if losses.keys() != reference.keys():
        raise ValueError("Sweep candidates do not match")
    predicted = sorted(losses, key=losses.get)
    actual = sorted(reference, key=lambda k: -float(reference[k]["score"]))
    selected = sweep_name([selection[inst] for inst in model.options])
    n = len(actual)
    rho = 1 - 6 * sum((i-actual.index(k))**2 for i,k in enumerate(predicted)) / (n*(n*n-1))
    return {"combinations": n, "selected": selected, "actual_rank": actual.index(selected)+1,
            "best_predicted": predicted[0], "best_actual": actual[0], "spearman": rho,
            "wns_mae_ps": {k: statistics.mean(v) for k, v in errors.items()},
            "wns_max_error_ps": {k: max(v) for k, v in errors.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("result", type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    selection = json.loads(args.result.read_text())["selected"]
    print(json.dumps(compare(Model(args.export), selection), indent=2))
