"""Compare the AES timing model against independent OpenSTA reports in ps."""
import argparse
import json
from pathlib import Path

import torch

from .aes import AES
from .network import Network, ids
from .timing import CORNERS, EDGES, tensor


def gradient_check(model, mode):
    """Check a first-level logit against the end-to-end timing loss."""
    net = model.net
    logits = (7. * net.original).requires_grad_()

    def loss(u):
        return model.evaluate(net.probabilities(u), mode, tau=.2).metrics().sum()

    loss(logits).backward()
    grad = logits.grad
    if not torch.isfinite(grad).all():
        raise FloatingPointError("Nonfinite timing derivatives")
    first = ids([net.index[i] for i in net.levels[0]])
    j = first[grad[first].abs().argmax()]
    eps = 1e-4
    delta = torch.zeros_like(logits)
    delta[j] = eps
    with torch.no_grad():
        numerical = (loss(logits+delta) - loss(logits-delta)) / (2*eps)
    if grad[j].abs() < 1e-8:
        raise ValueError("No gradient on first logic level")
    torch.testing.assert_close(grad[j], numerical, rtol=1e-4, atol=1e-6)
    return dict(logit=int(j), analytical=float(grad[j]), numerical=float(numerical),
                nonzero_logits=int(grad.count_nonzero()))


def compare(model, mode):
    net = model.net
    prefix = net.directory / model.corner
    result = model.evaluate(net.original, mode)
    with Path(f"{prefix}_{mode}_slack.tsv").open() as f:
        refs = {p: float(val) for p, val in map(str.split, f)}
    if set(model.endpoints) != refs.keys():
        raise ValueError("OpenSTA and model endpoints differ")
    expected = tensor([refs[p] for p in model.endpoints])
    err = (result.slack - expected).abs()
    summary = dict(endpoints=len(expected), mae_ps=float(err.mean()), maximum_ps=float(err.max()),
                   worst_endpoint=model.endpoints[err.argmax()],
                   opensta_ps=[float(expected.min()), float(expected.clamp_max(0).sum())],
                   predicted_ps=result.metrics().tolist())
    with Path(f"{prefix}_reference.tsv").open() as f:
        observations = [(net.locations[name], EDGES.index(rf), float(a), float(s))
                        for name, k, rf, a, s in map(str.split, f) if k == mode]
    i, j, a, s = zip(*observations)
    if len(set(zip(i, j))) != 2 * len(net.locations):
        raise ValueError("Missing output transitions in reference")
    ix = ids(i), ids(j)
    arrival_error = (result.arrival[ix] - tensor(a)).abs()
    slew_error = (result.slew[ix] - tensor(s)).abs()
    stats = []
    start = len(net.inputs)
    for level, length in enumerate([model.regs] + [block.count//2 for block in model.levels]):
        selected = (ix[0] >= start) & (ix[0] < start + length)
        stats.append(dict(level=level, transitions=int(selected.sum()),
                          arrival_mae_ps=float(arrival_error[selected].mean()),
                          slew_mae_ps=float(slew_error[selected].mean())))
        start += length
    summary["levels"] = stats
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(3)
    net = Network(args.export)
    results = {}
    for corner in CORNERS:
        model = AES(net, corner)
        results[corner] = {}
        for mode in ("max", "min"):
            report = compare(model, mode)
            report["gradient"] = gradient_check(model, mode)
            results[corner][mode] = report
            print(corner, mode, "WNS/TNS (ps)", report["opensta_ps"], "->",
                  report["predicted_ps"], "endpoint MAE (ps)", report["mae_ps"], flush=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
