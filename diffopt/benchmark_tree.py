"""Check fused and eager AES branch timing and four gradient groups on the same GPU."""
import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import torch

from . import movement, position, steiner
from .aes import AES
from .network import Network
from .timing import CORNERS


def measure(model, forest, params, mode, fast):
    forest.fast = fast
    u, b, xy, shift = params
    torch.cuda.synchronize()
    start = perf_counter()
    result = model.evaluate(model.net.probabilities(u), mode, tau=.2,
                            buffers=b.softmax(1), positions=xy, shifts=shift)
    # JPEG output hold has no constraint. Exclude the large sentinel from
    # error statistics and the benchmark's synthetic gradient objective.
    slack = result.slack
    if model.net.design == "jpeg" and mode == "min":
        slack = slack[:model.regs]
    grads = torch.autograd.grad(slack.sum(), params)
    torch.cuda.synchronize()
    return perf_counter()-start, (slack.detach(), *grads)


def benchmark(directory, repeats):
    torch.set_num_threads(3)
    torch.manual_seed(14)
    net = Network(directory, movable=True)
    models = [AES(net, c) for c in CORNERS]
    for model in models:
        position.prepare(model)
        model.to("cuda")
    place = movement.Placement(net, models[0], cross=True)
    forest = steiner.Forest(net, models[0], backend="triton")
    for m in models:
        movement.prepare(m, place.order, place.rows)
        forest.prepare(m)
    device = net.original.device
    def rand(*shape):
        return torch.randn(*shape, device=device, dtype=net.original.dtype)
    # Include nonuniform probabilities, off-center buffers and displaced cells.
    b = rand(forest.count,3)
    b[:,0] += 4.
    params = [4.*net.original + .2*rand(len(net.original)), b, rand(forest.count,2),
              rand(len(net.options),2)*place.active[:,None]*.15]
    for p in params:
        p.requires_grad_()
    names = ["slack_ps","cell_logits","buffer_logits","buffer_xy","cell_xy"]
    errors = dict.fromkeys(names,0.)
    times = [[],[]]
    for i in range(repeats+1):
        elapsed = [0.,0.]
        for model in models:
            for mode in ("max","min"):
                outputs = {}
                for fast in (bool(i%2), not bool(i%2)):
                    duration, outputs[fast] = measure(model,forest,params,mode,fast)
                    elapsed[fast] += duration
                for name,ref,actual in zip(names,outputs[False],outputs[True]):
                    torch.testing.assert_close(actual,ref,rtol=1e-7,atol=1e-8)
                    errors[name] = max(errors[name],float((actual-ref).abs().max()))
        print("warmup" if i==0 else i, elapsed, flush=True)
        if i:
            for series,value in zip(times,elapsed):
                series.append(value)
    eager,fused = map(median,times)
    return dict(gpu=torch.cuda.get_device_name(),torch=torch.__version__,repeats=repeats,
                eager_s=times[0],fused_s=times[1],median_speedup=eager/fused,
                max_abs_errors=errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export",type=Path)
    parser.add_argument("--repeats",type=int,default=3)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    if not torch.cuda.is_available() or args.repeats < 1 or args.output.exists():
        parser.error("Require CUDA, positive repeats and a new output path")
    report = benchmark(args.export,args.repeats)
    print(json.dumps(report,indent=2))
    args.output.write_text(json.dumps(report,indent=2)+"\n")
