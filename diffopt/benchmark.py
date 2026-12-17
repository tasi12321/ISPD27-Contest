"""Warm AES timing + gradient benchmark. Excludes extraction and tensor setup."""
import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import torch

from .aes import AES
from .network import Network
from .timing import CORNERS


def measure(models, device, repeats):
    def sync():
        if device == "cuda":
            torch.cuda.synchronize()

    for model in models:
        model.to(device)
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    net = models[0].net
    logits = (net.original * 7).requires_grad_()
    timings = []
    for iteration in range(repeats + 1):
        logits.grad = None
        slacks = []
        sync()
        start = perf_counter()
        for model in models:
            for mode in ("max", "min"):
                result = model.evaluate(net.probabilities(logits), mode, tau=.2)
                slacks.append(result.slack.detach())
                result.metrics().sum().backward()
        sync()
        if iteration:
            timings.append(perf_counter() - start)
    print(device, timings, flush=True)
    return median(timings), torch.stack(slacks).cpu(), logits.grad.cpu()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1 or not torch.cuda.is_available():
        parser.error("Require a CUDA device and positive repeat count")
    torch.set_num_threads(3)
    net = Network(args.export)
    models = [AES(net, c) for c in CORNERS]
    cpu, ref, grad = measure(models, "cpu", args.repeats)
    gpu, actual, gpu_grad = measure(models, "cuda", args.repeats)
    report = dict(gpu=torch.cuda.get_device_name(), torch=torch.__version__,
                  cuda=torch.version.cuda, repeats=args.repeats, cpu_threads=3,
                  cpu_s=cpu, cuda_s=gpu, speedup=cpu/gpu,
                  peak_allocated_mib=torch.cuda.max_memory_allocated()/2**20,
                  peak_reserved_mib=torch.cuda.max_memory_reserved()/2**20,
                  max_slack_diff_ps=float((ref-actual).abs().max()),
                  max_gradient_diff=float((grad-gpu_grad).abs().max()))
    print(json.dumps(report, indent=2))
    torch.testing.assert_close(ref, actual, atol=1e-8, rtol=1e-9)
    torch.testing.assert_close(grad, gpu_grad, atol=1e-8, rtol=1e-7)
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
