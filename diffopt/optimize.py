"""Optimize cell logits without consulting any candidate evaluations."""
import argparse
import csv
import json
from pathlib import Path
import torch

from .circuit import ROOT, write_design
from .timing import CORNERS, Model, tensor


class Objective:
    """Provisional weights. Use unconditional Liberty leakage as a power proxy."""
    def __init__(self, model):
        self.model = model
        cfg = json.loads((ROOT / "evaluator/config/scoring_config.json").read_text())
        self.weights = cfg["weights"]
        self.scenes = [cfg["scenarios"][c] for c in CORNERS]
        self.setup_weight = tensor([s["weight"] for s in self.scenes])
        self.hold_weight = tensor([s["hold_weight"] for s in self.scenes])
        metrics = ("wns", "tns")
        self.tolerance = tensor([[s[f"hold_{m}_tolerance_ns"] * 1000 for m in metrics]
                                 for s in self.scenes])
        self.hold = tensor([self.weights["hold_"+m] for m in metrics])
        self.setup = tensor([self.weights["setup_"+m] for m in metrics])
        # A 1 ps floor avoids unbounded gradients for corners with zero violations.
        self.scale = (-model.metrics(model.original)[:, 0]).clamp_min(1.)
        with (ROOT / "evaluator/reference_results/halfadder/baseline.csv").open() as f:
            watts = {r["corner"]: float(r["leakage_power_w"]) for r in csv.DictReader(f)}
        self.base_leak_pw = tensor([watts[c] * 1e12 for c in CORNERS])

    def __call__(self, p, tau=0.):
        timing = self.model.metrics(p, tau)
        setup = (-timing[:, 0] / self.scale * self.setup).sum(1)
        hold = ((-timing[:, 1] / self.tolerance - 1).relu() * self.hold).sum(1)
        leakage = ((p - self.model.original) * self.model.leakage).sum((1, 2))
        power = self.weights["leakage_power"] * leakage / self.base_leak_pw
        return self.setup_weight @ (setup + power) + self.hold_weight @ hold


def optimize(model, steps=100):
    objective = Objective(model)
    logits = (model.original * 3).requires_grad_()
    adam = torch.optim.Adam([logits], lr=0.25)
    proposals = {}
    for step in range(steps+1):
        frac = step / steps
        prob = logits.softmax(-1)
        # Keep the best real design visited, not the best fractional mixture.
        ids = tuple(prob.detach().argmax(-1).tolist())
        if ids not in proposals:
            discrete = torch.zeros_like(prob).scatter_(1, tensor(ids).long()[:, None], 1.)
            proposals[ids] = float(objective(discrete))
        if step == steps:
            break
        penalty = (1 - prob.square().sum(1)) / (1 - 1/prob.size(1))
        loss = objective(prob, tau=0.3*(1-frac)+0.01) + 0.25 * frac**2 * penalty.sum()
        adam.zero_grad()
        loss.backward()
        if not torch.isfinite(logits.grad).all():
            raise FloatingPointError("Non-finite gradient")
        adam.step()
    return min(proposals, key=proposals.get), proposals, prob.detach()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="OpenROAD halfadder export directory")
    parser.add_argument("output", type=Path, help="New output directory")
    parser.add_argument("--steps", type=int, default=100)
    args = parser.parse_args()
    if args.steps < 1 or args.output.exists():
        parser.error("Require positive steps and a fresh output directory")
    torch.set_num_threads(1)
    model = Model(args.export)
    ids, proposals, prob = optimize(model, args.steps)
    choices = {name: opts[i] for (name, opts), i in zip(model.options.items(), ids)}
    write_design(ROOT / "benchmarks/halfadder", args.output, model.options, choices)
    p = torch.zeros_like(prob).scatter_(1, tensor(ids).long()[:, None], 1.)
    result = {"selected": choices, "options": model.options, "final_probabilities": prob.tolist(),
              "visited": [{"indices": k, "loss": v} for k, v in proposals.items()],
              "timing_ps": {c: dict(zip(("setup_wns", "setup_tns", "hold_wns", "hold_tns"),
                                        row.flatten().tolist()))
                            for c, row in zip(CORNERS, model.metrics(p))}}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
