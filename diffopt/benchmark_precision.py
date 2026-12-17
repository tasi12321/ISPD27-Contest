"""Compare compact GPU STA on identical perturbed inputs, one precision at a time."""
import argparse
import gc
import json
from pathlib import Path
from statistics import median

import torch

from . import movement, position, steiner
from .aes import AES
from .benchmark_tree import measure
from .network import Network
from .timing import CORNERS


def run(models, dtype, repeats, fused=False):
    net = models[0].net
    for model in models:
        model.to("cuda", dtype)
        model.bank.fused = fused
    place = movement.Placement(net, models[0], cross=True)
    forest = steiner.Forest(net, models[0], backend="triton")
    for model in models:
        movement.prepare(model, place.order, place.rows)
        forest.prepare(model)
        model.calibrate_endpoints()
    rng = torch.Generator().manual_seed(14)
    def rand(*shape):
        return torch.randn(*shape, dtype=torch.float64, generator=rng).to(net.original)
    b = rand(forest.count, 3)
    b[:, 0] += 4.
    params = [4.*net.original + .2*rand(len(net.original)), b, rand(forest.count, 2),
              rand(len(net.options), 2)*place.active[:, None]*.15]
    for p in params:
        p.requires_grad_()
    outputs, times = {}, []
    gc.collect()
    for step in range(repeats+1):
        if step == 1:
            resident = torch.cuda.memory_allocated()
            torch.cuda.reset_peak_memory_stats()
        elapsed = 0.
        for model in models:
            for mode in ("max", "min"):
                dt, values = measure(model, forest, params, mode, True)
                elapsed += dt
                if step == repeats:
                    outputs[model.corner, mode] = [v.cpu().double() for v in values]
                del values
        if step:
            times.append(elapsed)
    peak = torch.cuda.max_memory_allocated()
    stats = dict(resident_mib=resident/2**20, transient_mib=(peak-resident)/2**20,
                 peak_mib=peak/2**20, times_s=times, median_s=median(times))
    return stats, outputs


def compare(ref, test):
    errors = {}
    for j, name in enumerate(("slack_ps", "cell_logits", "buffer_logits", "buffer_xy", "cell_xy")):
        a = torch.cat([v[j].flatten() for v in ref.values()])
        b = torch.cat([test[k][j].flatten() for k in ref])
        if not (torch.isfinite(a).all() and torch.isfinite(b).all()):
            raise FloatingPointError(name)
        delta = (a-b).abs()
        errors[name] = dict(max_abs=delta.max().item(), mean_abs=delta.mean().item())
        if j:
            errors[name]["relative_l2"] = (delta.norm()/a.norm().clamp_min(1e-20)).item()
    return errors


def benchmark(directory, design, repeats, include_fused):
    torch.set_num_threads(3)
    net = Network(directory, movable=True, design=design)
    models = [AES(net, c, "compact") for c in CORNERS]
    for model in models:
        position.prepare(model)
    report = dict(design=design, gpu=torch.cuda.get_device_name(), torch=torch.__version__)
    report["fp64"], ref = run(models, torch.float64, repeats)
    print("fp64", report["fp64"], flush=True)
    for fused in ([False, True] if include_fused else [False]):
        name = "fp32_fused" if fused else "fp32"
        stats, outputs = run(models, torch.float32, repeats, fused)
        stats["errors_vs_fp64"] = compare(ref, outputs)
        report[name] = stats
        print(name, stats, flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("design", choices=("aes", "jpeg"))
    parser.add_argument("export", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--include-fused", action="store_true")
    args = parser.parse_args()
    if not torch.cuda.is_available() or args.repeats < 1 or args.output.exists():
        parser.error("Require CUDA, positive repeats and a new output path")
    result = benchmark(args.export, args.design, args.repeats, args.include_fused)
    args.output.write_text(json.dumps(result, indent=2)+"\n")
