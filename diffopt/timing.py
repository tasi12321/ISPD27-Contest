"""Differentiable register -> one gate -> register model for the halfadder fixture."""
from collections import defaultdict
import json
import math

import torch

from .circuit import candidates, read_spef
from .liberty import LUT, library

CORNERS = ("BC", "TC", "WC")
EDGES = ("rise", "fall")


def tensor(values):
    return torch.tensor(values, dtype=torch.float64)


def reduce_paths(values, tau, sign):
    if tau == 0:
        return values.amax() if sign > 0 else values.amin()
    return sign * tau * torch.logsumexp(sign * values / tau, dim=0)


def boundaries(checks):
    """Remove the original setup/hold margin, keeping skew, uncertainty and CRPR."""
    fixed, paths = {}, {}
    for p in checks:
        points = p["source_path"]
        if len(points) == 2 and (not points[0]["instance"] or not points[-1]["instance"]):
            # These input->DFF and DFF->output paths contain no resizable load.
            end = p["endpoint"]
            fixed[end] = min(fixed.get(end, math.inf), p["slack"] * 1e12)
            continue
        if len(points) != 4 or points[1]["instance"] != points[2]["instance"]:
            raise ValueError("Only single-stage register paths are supported")
        key = tuple(q["pin"].replace("/", ":") for q in points)
        launch = p["source_clock_path"][-1]
        capture = p["target_clock_path"][-1]
        sign = 1 if p["path_type"] == "max" else -1
        budget = (p["required_time"] + sign * p["margin"] - launch["arrival"]) * 1e12
        paths[key] = (points, launch["slew"] * 1e12, capture["slew"] * 1e12, budget)
    return fixed, paths


def transitions(arcs, inp, out):
    prefix = (out, inp, "combinational")
    senses = {k[-1] for k in arcs if k[:3] == prefix}
    # BC RVT also contains an unconditional fallback for the two conditional arcs.
    if {"positive_unate", "negative_unate"} <= senses:
        senses.discard("non_unate")
    if not senses or not senses <= {"positive_unate", "negative_unate"}:
        raise ValueError(f"Unsupported timing senses {senses} for {prefix}")
    for sense in sorted(senses):
        inputs = EDGES if sense == "positive_unate" else EDGES[::-1]
        for edge, rf in zip(inputs, EDGES):
            yield (*prefix, sense), edge, rf


class Model:
    """Compile all arcs into batched lookup tables. One shared probability per cell."""
    def __init__(self, directory):
        self.options = candidates(directory)
        sizes = {len(o) for o in self.options.values()}
        if len(sizes) != 1 or len(self.options) != 2:
            raise ValueError("This timing prototype requires the halfadder topology")
        self.gate_index = {name: i for i, name in enumerate(self.options)}
        self.shape = len(self.options), sizes.pop()
        self.original = torch.zeros(self.shape, dtype=torch.float64)
        self.original[:, 0] = 1.
        self.fixed, self.endpoints, self.transitions = {}, defaultdict(list), defaultdict(list)
        tables, data, leakage = defaultdict(list), defaultdict(list), []
        for corner in CORNERS:
            reports = [boundaries(json.loads((directory / f"{corner}_{delay}.json").read_text())["checks"])
                       for delay in ("max", "min")]
            points = [q for _, paths in reports for path in paths.values() for q in path[0]]
            nets = {q["net"] for q in points}
            trees = read_spef(directory / f"parasitics_{corner}.spef", nets)
            needed = {m for opts in self.options.values() for m in opts} | {q["cell"] for q in points}
            lib = library(corner, needed)
            leakage.append([[lib[m].leakage for m in opts] for opts in self.options.values()])
            for mode, (fixed, paths) in enumerate(reports):
                scene = corner, mode
                self.fixed[scene] = tensor(list(fixed.values()))
                if len(paths) != 4 or len(fixed) != 4:
                    raise ValueError(f"Incomplete halfadder paths for {scene}")
                for pins, boundary in paths.items():
                    self._compile_path(scene, pins, boundary, lib, trees, data, tables)
        self.leakage = tensor(leakage)
        self.lut = {k: LUT(v) for k, v in tables.items()}
        self.gates = torch.tensor(data.pop("gate"))
        self.d = {k: torch.stack(v) if k in ("load", "wire") else tensor(v)
                  for k, v in data.items()}
        if len(self.endpoints) != len(self.fixed) * len(self.options):
            raise ValueError("Incomplete timing paths")

    def _input_rc(self, tree, sink_pin, lib, edge, mode):
        # Elmore is affine in sink capacitances. Compute the wire intercept
        # and the coefficient for each independent cell choice separately.
        loads = {}
        for sink in tree.sinks:
            inst, term = sink.split(":")
            cap = torch.zeros_like(self.original)
            cap[self.gate_index[inst]] = tensor([
                lib[m].caps[term, edge][1-mode] for m in self.options[inst]])
            loads[sink] = cap
        total, delays = tree.elmore(loads)
        base, wire = tree.elmore(dict.fromkeys(loads, 0.))
        return base, total - base, wire[sink_pin], delays[sink_pin] - wire[sink_pin]

    def _compile_path(self, scene, pins, boundary, lib, trees, data, tables):
        _, mode = scene
        path, clk_in, clk_out, budget = boundary
        src, inp, out, dst = pins
        g = path[1]["instance"]
        masters = self.options[g]
        if masters[0] != path[1]["cell"]:
            raise ValueError("Timing and cell exports disagree")
        source, target = lib[path[0]["cell"]], lib[path[-1]["cell"]]
        launch = source.arcs[src.split(":")[1], "CLK", "rising_edge", None]
        check = ("setup_rising", "hold_rising")[mode]
        dpin = dst.split(":")[1]
        constraint = target.arcs[dpin, "CLK", check, None]
        tree_in, tree_out = trees[path[0]["net"]], trees[path[2]["net"]]
        if (tree_in.root, tree_out.root) != (src, out):
            raise ValueError("Path and SPEF disagree")
        arcs = lib[masters[0]].arcs
        for key, edge, rf in transitions(arcs, inp.split(":")[1], out.split(":")[1]):
            base, load, bias, wire = self._input_rc(tree_in, inp, lib, edge, mode)
            data["base_load"].append(base)
            data["load"].append(load)
            data["base_wire"].append(bias)
            data["wire"].append(wire)
            load_y, wire_y = tree_out.elmore({dst: target.caps[dpin, rf][1-mode]})
            index = len(data["gate"])
            self.endpoints[scene, dst].append(index)
            self.transitions[scene, dst, rf].append(index)
            data["gate"].append(self.gate_index[g])
            data["clock"].append(clk_in)
            data["capture"].append(clk_out)
            data["budget"].append(budget)
            data["load_y"].append(load_y)
            data["wire_y"].append(wire_y[dst])
            data["sign"].append(1 if mode == 0 else -1)
            tables["cq"].append(launch["cell_"+edge])
            tables["qslew"].append(launch[edge+"_transition"])
            tables["check"].append(constraint[rf+"_constraint"])
            for master in masters:
                arc = lib[master].arcs[key]
                tables["delay"].append(arc["cell_"+rf])
                tables["slew"].append(arc[rf+"_transition"])

    def metrics(self, p, tau=0.):
        d, lut = self.d, self.lut
        load = d["base_load"] + (p * d["load"]).sum((1, 2))
        wire = d["base_wire"] + (p * d["wire"]).sum((1, 2))
        cq = lut["cq"](d["clock"], load)
        q_slew = lut["qslew"](d["clock"], load)
        slew_in = torch.hypot(q_slew, math.log(9) * wire)
        prob = p[self.gates]
        args = (slew_in.repeat_interleave(p.size(1)), d["load_y"].repeat_interleave(p.size(1)))
        delay = (prob * lut["delay"](*args).view_as(prob)).sum(-1)
        slew = (prob * lut["slew"](*args).view_as(prob)).sum(-1)
        # STA propagates one transition per output polarity and analysis mode.
        propagated = torch.empty_like(slew)
        for ((corner, mode), dst, rf), indices in self.transitions.items():
            propagated[indices] = reduce_paths(slew[indices], tau, 1 if mode == 0 else -1)
        data_slew = torch.hypot(propagated, math.log(9) * d["wire_y"])
        margin = lut["check"](data_slew, d["capture"])
        arrival = cq + wire + delay + d["wire_y"]
        slack = d["sign"] * (d["budget"] - arrival) - margin
        result = []
        for scene, fixed in self.fixed.items():
            variable = [reduce_paths(slack[ids], tau, -1)
                        for (key, _), ids in self.endpoints.items() if key == scene]
            endpoints = torch.cat([fixed, torch.stack(variable)]).clamp_max(0)
            result.append(torch.stack([endpoints.amin(), endpoints.sum()]))
        return torch.stack(result).reshape(len(CORNERS), 2, 2)
