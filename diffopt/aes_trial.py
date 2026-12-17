"""One gradient-guided batch of AES VT changes for an independent reroute test."""
import argparse
import json
from pathlib import Path

import torch

from .aes import AES
from .circuit import ROOT, write_design
from .network import Network
from .timing import CORNERS


def propose(net, models, limit):
    # Directional derivative for moving mass from the current cell to another
    # threshold variant. Average normalized TNS over corners, discourage hold loss.
    p = net.original.clone().requires_grad_()
    for model in models:
        for mode, weight in (("max", 1.), ("min", .1)):
            slack = model.evaluate(p, mode, tau=0.2).slack
            cost = (-slack).relu().sum()
            (weight * cost / cost.detach().clamp_min(100.)).backward()
    if not torch.isfinite(p.grad).all():
        raise FloatingPointError("Non-finite gradient")
    gradient = p.grad.cpu().tolist()
    proposals = []
    for inst, options in net.choices.items():
        start = net.index[inst]
        current = options[0].rsplit("_", 1)[0]
        gains = [(gradient[start] - gradient[start+j], m) for j, m in enumerate(options)
                 if m.rsplit("_", 1)[0] == current]
        gain, master = max(gains)
        if gain > 0:
            proposals.append((gain, inst, master))
    return {i: m for _, i, m in sorted(proposals, reverse=True)[:limit]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--limit", type=int, default=128)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    args = parser.parse_args()
    if args.device == "cuda" and not torch.cuda.is_available():
        parser.error("CUDA requested but unavailable in this PyTorch environment")
    if args.limit < 1 or args.output.exists():
        parser.error("Use a positive limit and a new output directory")
    torch.set_num_threads(3)
    net = Network(args.export)
    models = [AES(net, c) for c in CORNERS]
    for model in models:
        model.to(args.device)
    swaps = propose(net, models, args.limit)
    if not swaps:
        raise ValueError("No improving VT directions found")
    p = net.original.clone()
    for inst, master in swaps.items():
        j = net.index[inst]
        p[j] = 0.
        p[j + net.options[inst].index(master)] = 1.
    estimate = {}
    for model in models:
        estimate[model.corner] = {
            mode: {label: model.evaluate(state, mode).metrics().tolist()
                   for label, state in (("initial", net.original), ("candidate", p))}
            for mode in ("max", "min")}
    selected = {i: swaps.get(i, opts[0]) for i, opts in net.choices.items()}
    write_design(ROOT / "benchmarks/aes", args.output, net.choices, selected)
    print(f"{len(swaps)} VT swaps", json.dumps(estimate, indent=2))
    (args.output / "trial.json").write_text(json.dumps(
        {"device": args.device, "predicted_wns_tns_ps": estimate, "changes": swaps}, indent=2) + "\n")


if __name__ == "__main__":
    main()
