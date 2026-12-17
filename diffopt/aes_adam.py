"""Joint sizing, VT, buffering and optional row movement across AES and JPEG corners."""
import argparse
import json
from pathlib import Path
from time import perf_counter

import torch

from .aes import AES
from . import hold, position, movement, steiner
from .circuit import ROOT, write_design
from .network import Network
from .timing import CORNERS


def project(net, logits):
    """Pick one candidate per instance, breaking ties by candidate order."""
    group = net.group
    peak = logits.new_full((len(net.options),), -torch.inf)
    peak.scatter_reduce_(0, group, logits, "amax")
    indices = torch.arange(len(group), device=group.device)
    winners = torch.where(logits == peak[group], indices, len(group))
    best = group.new_full(peak.shape, len(group))
    best.scatter_reduce_(0, group, winners, "amin")
    return torch.zeros_like(logits).scatter_(0, best, 1.)


def penalty(net, p, counts):
    # Paper Eq. 26, singleton groups have no decision to regularize.
    squared = p.new_zeros(len(counts)).index_add_(0, net.group, p.square())
    return ((1-squared) * counts / (counts-1).clamp_min(1)).sum() / len(net.choices)


class Objective:
    def __init__(self, net, models):
        cfg = json.loads((ROOT / "evaluator/config/scoring_config.json").read_text())
        self.net, self.models = net, models
        self.place = None
        self.scales = {}
        self.erc = {}
        self.buffer_cost = net.original.new_tensor([.00003, .000036])
        self.leakage = torch.zeros_like(net.original)
        w = cfg["weights"]
        for model in models:
            scene = cfg["scenarios"][model.corner]
            initial = model.evaluate(net.original, "max")
            model.calibrate_slew(initial)
            base = -initial.metrics()
            floors = net.original.new_tensor([320., 1.])
            self.erc[model.corner] = (scene["weight"] * net.original.new_tensor([w["slew"], w["cap"]])
                                      / model.violations(net.original, initial).maximum(floors))
            self.scales[model.corner, "max"] = (
                net.original.new_tensor([w["setup_wns"], w["setup_tns"]]) * scene["weight"],
                base.clamp_min(1.))
            self.scales[model.corner, "min"] = (
                net.original.new_tensor([w["hold_wns"], w["hold_tns"]]) * scene["hold_weight"],
                net.original.new_tensor([scene["hold_wns_tolerance_ns"]*1000,
                                         scene["hold_tns_tolerance_ns"]*1000]))
            if hasattr(model, "buffer_leakage"):
                self.buffer_cost += (scene["weight"] * w["leakage_power"] * model.buffer_leakage
                                     / (net.original @ model.leakage).clamp_min(1.))
            self.leakage += (scene["weight"] * w["leakage_power"] * model.leakage
                             / (net.original @ model.leakage).clamp_min(1.))

    def timing(self, corner, mode, metrics):
        weight, scale = self.scales[corner, mode]
        ratio = -metrics / scale
        if mode == "min":
            ratio = (ratio - 1).relu()
        return weight @ ratio

    def loss(self, model, mode, result, p):
        value = self.timing(model.corner, mode, result.metrics())
        if mode == "max":
            return value + self.erc[model.corner] @ model.violations(p, result)
        # Give all near-critical endpoints a gradient even when WNS is stuck.
        margin = (-result.slack - 8.).relu()
        return value + self.scales[model.corner, mode][0][0] * margin.sum() / 150.

    def backward(self, logits, fraction, counts, buffer_logits=None, positions=None):
        # Accumulate on a detached probability leaf so only one STA graph
        # needs to reside in memory. Apply the softmax Jacobian once per step.
        prob = self.net.probabilities(logits)
        p = prob.detach().requires_grad_()
        kwargs = {}
        if buffer_logits is not None:
            soft = buffer_logits.softmax(1)
            q = soft.detach().requires_grad_()
            kwargs["buffers"] = q
            if positions is not None:
                kwargs["positions"] = positions
        for model in self.models:
            for mode in ("max", "min"):
                if self.place:
                    kwargs["shifts"] = self.place.shift()
                result = model.evaluate(p, mode, tau=.3*(1-fraction)+.02, **kwargs)
                self.loss(model, mode, result, p).backward()
        if self.place:
            self.place.loss(p,q,positions).backward()
            if not torch.isfinite(self.place.raw.grad).all():
                raise FloatingPointError("Non-finite cell movement gradient")
        if positions is not None and not torch.isfinite(positions.grad).all():
            raise FloatingPointError("Non-finite position gradient")
        reg = .25 * fraction**2 * penalty(self.net, prob, counts)
        if buffer_logits is not None:
            extra = soft[:, 1:].sum(0) @ self.buffer_cost
            extra += .12 * fraction**2 * (1-soft.square().sum(1)).mean()
            torch.autograd.backward((soft, extra), (q.grad, None))
            if not torch.isfinite(buffer_logits.grad).all():
                raise FloatingPointError("Non-finite buffer gradient")
        torch.autograd.backward((prob, reg), (p.grad + self.leakage, None))
        if not torch.isfinite(logits.grad).all():
            raise FloatingPointError("Non-finite sizing gradient")

    @torch.no_grad()
    def assess(self, p, step, buffers=None, positions=None):
        metrics = {}
        cost = self.leakage @ (p-self.net.original)
        if buffers is not None:
            cost += buffers[:, 1:].sum(0) @ self.buffer_cost
        for model in self.models:
            metrics[model.corner] = {}
            for mode in ("max", "min"):
                result = model.evaluate(p, mode, buffers=buffers, positions=positions,
                                        shifts=self.place.shift() if self.place else None)
                values = result.metrics()
                cost += self.loss(model, mode, result, p)
                if mode == "max":
                    metrics[model.corner]["slew_ps_cap_ff"] = model.violations(p, result).tolist()
                metrics[model.corner][mode] = values.tolist()
        return dict(step=step, buffers=0 if buffers is None else int(buffers[:, 1:].sum()), loss=float(cost), wns_tns_ps=metrics,
                    changes=int(((1-self.net.original) @ p).item()))


@torch.no_grad()
def repair_slew(objective, best, history, step, buffers=None, positions=None):
    """Recheck discrete alternatives on the few remaining slow drivers."""
    net = objective.net
    kwargs = {} if buffers is None else {"buffers": buffers}
    if positions is not None:
        kwargs["positions"] = positions
    drivers = set()
    for model in objective.models:
        if getattr(objective, "place", None):
            result = model.evaluate(best, "max", shifts=objective.place.shift(), **kwargs)
        else:
            result = model.evaluate(best, "max", **kwargs)
        slow = (result.slew + model.slew_offset).amax(1) > 315.
        for j in slow.nonzero().flatten().tolist():
            if net.nets[j] in net.drivers:
                drivers.add(net.drivers[net.nets[j]][0])
    report = objective.assess(best, step, **kwargs)
    for inst in sorted(drivers & net.choices.keys()):
        start, count = net.index[inst], len(net.options[inst])
        current = int(best[start:start+count].argmax())
        for k in range(count):
            if k == current:
                continue
            candidate = best.clone()
            candidate[start:start+count] = 0.
            candidate[start+k] = 1.
            trial = objective.assess(candidate, step, **kwargs)
            if trial["loss"] < report["loss"]:
                best, report = candidate, trial
    history.append(dict(report, stage="slew_repair"))
    return best


def optimize(net, models, steps, lr, joint=False, locate=False, place=None):
    objective = Objective(net, models)
    objective.place = place
    logits = (4. * net.original).requires_grad_()
    counts = torch.bincount(net.group).to(logits.dtype)
    buffer_logits = best_q = q = None
    xy = best_xy = None
    forest = getattr(models[0], "forest", None)
    count = forest.count if forest else len(net.regs)
    params = [logits]
    if joint:
        buffer_logits = logits.new_tensor([4., 0., 0.]).repeat(count, 1)
        if forest:
            buffer_logits[:,0] = 9.
            buffer_logits[forest.registers,0] = 4.
        buffer_logits.requires_grad_()
        params.append(buffer_logits)
    if locate:
        xy = logits.new_zeros((count, 2), requires_grad=True)
        params.append(xy)
    if place:
        params.append(place.raw)
    optimizer = torch.optim.Adam(params, lr=lr)
    best = net.original
    history = [objective.assess(best, 0)]
    best_cost = history[0]["loss"]
    best_step = 0
    for step in range(1, steps+1):
        optimizer.zero_grad(set_to_none=True)
        objective.backward(logits, step/steps, counts, buffer_logits, xy)
        optimizer.step()
        if step % 5 == 0 or step == steps:
            candidate = project(net, logits.detach())
            if joint:
                q = torch.zeros_like(buffer_logits).scatter_(1, buffer_logits.argmax(1, keepdim=True), 1.)
            report = objective.assess(candidate, step, q, xy)
            history.append(report)
            print(step, report["loss"], report["changes"], report["buffers"], flush=True)
            if report["loss"] < best_cost:
                best_q = q
                if place:
                    best_raw = place.raw.detach().clone()
                if locate:
                    best_xy = xy.detach().clone()
                best, best_cost, best_step = candidate, report["loss"], step
    if not best_step:
        raise RuntimeError("No improving discrete checkpoint. Try more steps.")
    if place:
        with torch.no_grad():
            place.raw.copy_(best_raw)
    best = repair_slew(objective, best, history, best_step, best_q, best_xy)
    picks = best.nonzero().flatten().tolist()
    decisions = {inst: net.options[inst][idx-net.index[inst]]
                 for inst, idx in zip(net.options, picks) if inst in net.choices}
    masters = {}
    if forest:
        masters = {j:hold.BUFFERS[k-1] for j,k in enumerate(best_q.argmax(1).tolist()) if k}
        coords = forest.geometry(best_xy,place.shift().detach())[2].tolist()
        centers = {j:coords[j] for j in masters}
        return decisions, history, best_step, best, masters, centers
    if joint:
        masters = {reg: hold.BUFFERS[k-1] for reg, k in zip(net.regs, best_q.argmax(1).tolist()) if k}
    centers = {}
    if locate:
        model = models[0]
        src = model.src_xy.clone()
        if place:
            src += position.xy_shift(place.shift().detach()[model.reg_src])*movement.SITE
        coords = position.center(src, model.dst_xy, best_xy).tolist()
        centers = {net.regs[j]: coords[j] for j in model.movable.tolist() if net.regs[j] in masters}
    return decisions, history, best_step, best, masters, centers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fused-lut", action="store_true",
                        help="Use Triton cell interpolation and recompute partials during backward")
    parser.add_argument("--precision", choices=("fp64", "fp32"), default="fp64")
    parser.add_argument("--sta-mode", choices=("auto", "compact", "crpr"), default="auto",
                        help="Compact uses routed endpoint offsets. Auto selects AES CRPR or JPEG compact.")
    parser.add_argument("--design", choices=("aes", "jpeg"), default="aes")
    parser.add_argument("--steps", type=int, default=40)
    parser.add_argument("--lr", type=float, default=.35)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--repair-hold", action="store_true")
    group.add_argument("--joint-buffers", action="store_true")
    group.add_argument("--position", action="store_true", help="Joint buffers with trainable coordinates")
    group.add_argument("--move", action="store_true", help="Joint row movement and sizing")
    group.add_argument("--move-2d", action="store_true", help="Train x/y and legalize across adjacent rows")
    group.add_argument("--steiner",action="store_true",help="Joint buffering on Hanan-grid branches")
    parser.add_argument("--branch-backend", choices=("auto", "torch", "triton"), default="auto")
    args = parser.parse_args()
    if args.design == "jpeg" and args.sta_mode == "crpr":
        parser.error("JPEG export supports compact STA only")
    if args.design == "jpeg" and not args.steiner:
        parser.error("JPEG requires --steiner")
    if args.fused_lut and (not args.steiner or args.device != "cuda" or args.branch_backend == "torch"):
        parser.error("--fused-lut requires CUDA --steiner with Triton")
    if args.branch_backend != "auto" and not args.steiner:
        parser.error("--branch-backend requires --steiner")
    args.move_2d |= args.steiner
    args.move |= args.move_2d
    args.position |= args.move
    args.joint_buffers |= args.position
    if args.steps < 1 or args.lr <= 0 or args.output.exists():
        parser.error("Use positive steps, learning rate and a new output directory")
    if args.device == "cuda" and not torch.cuda.is_available():
        parser.error("CUDA is unavailable")
    torch.set_num_threads(3)
    start = perf_counter()
    net = Network(args.export, movable=args.move, design=args.design)
    models = [AES(net, c, args.sta_mode) for c in CORNERS]
    for model in models:
        if args.position:
            position.prepare(model)
        model.to(args.device, torch.float32 if args.precision == "fp32" else torch.float64)
    place = None
    if args.move:
        place = movement.Placement(net, models[0], cross=args.move_2d)
        for model in models:
            movement.prepare(model, place.order, place.rows)
    if args.steiner:
        forest = steiner.Forest(net, models[0], backend=args.branch_backend)
        if args.fused_lut and not forest.fast:
            parser.error("--fused-lut requires a supported Triton GPU")
        for model in models:
            model.bank.fused = args.fused_lut
            forest.prepare(model)
    sta_mode = models[0].clock.sta_mode
    if sta_mode == "compact":
        for model in models:
            model.calibrate_endpoints()
    ready = perf_counter()
    selected, history, best_step, best, masters, centers = optimize(
        net, models, args.steps, args.lr, args.joint_buffers, args.position, place)
    moves, stats = {}, {}
    if place:
        shifts = dict(zip(net.options, place.shift().detach().tolist()))
        protected = set()
        for model in models:
            initial = model.evaluate(net.original, "max")
            slow = (initial.slew + model.slew_offset).amax(1) > 315.
            protected.update(net.drivers[net.nets[j]][0] for j in slow.nonzero().flatten().tolist()
                             if net.nets[j] in net.drivers)
        moves, stats = place.rows.legalize(selected, shifts, protected, cross=args.move_2d)
    changes = {i: m for i, m in selected.items() if m != net.options[i][0]}
    drive = sum(m.rsplit("_", 1)[0] != net.options[i][0].rsplit("_", 1)[0]
                for i, m in changes.items())
    write_design(ROOT / "benchmarks" / net.design, args.output, net.choices, selected)
    if moves:
        movement.write_moves(args.output/f"{net.design}.def", moves)
    placements = []
    if args.repair_hold:
        placements = hold.insert(net, args.output, selected, hold.select(net, models, best))
    if args.steiner:
        placements = steiner.insert(forest, net, args.output, selected, masters, centers, moves)
    elif args.joint_buffers:
        placements = hold.insert(net, args.output, selected, masters, masters, centers, moves)
    report = dict(design=net.design, precision=args.precision, fused_lut=args.fused_lut, sta_mode=sta_mode, movement=stats, joint_buffers=args.joint_buffers, buffers=len(placements), device=args.device, steps=args.steps, lr=args.lr, best_step=best_step,
                  drive_changes=drive, vt_only=len(changes)-drive,
                  build_s=ready-start, optimize_and_write_s=perf_counter()-ready)
    if args.device == "cuda":
        report["peak_mib"] = torch.cuda.max_memory_allocated()/2**20
    if args.steiner:
        report["branch_backend"] = "triton" if forest.fast else "torch"
    print(report)
    report.update(steiner=args.steiner,move_2d=args.move_2d,
                  moved_x_dbu={i: v[0] if isinstance(v, tuple) else v for i,v in moves.items()},
                  changed_rows={i: v for i,v in moves.items() if isinstance(v, tuple)},
                  position=args.position, target_centers_dbu=centers, buffer_choices=masters, placements=placements, history=history, changes=changes)
    (args.output / "adam.json").write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
