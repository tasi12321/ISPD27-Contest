"""Static data connectivity and linear Elmore operators for the routed design."""
from collections import defaultdict

import torch

from .circuit import candidates, read_spef
from .graph import levelize
from .timing import tensor


def ids(seq):
    return torch.tensor(seq, dtype=torch.long)


def canonical(pin):
    # OpenDB escapes brackets, SPEF also escapes $, OpenSTA prints neither.
    return pin.replace("\\", "").replace(":", "/")


class Network:
    def __init__(self, directory, movable=False, design="aes"):
        self.design = design
        self.directory = directory
        self.levels, _ = levelize(directory)
        with (directory / "cells.tsv").open() as f:
            cells = {i: m for i, m, *_ in map(str.split, f)}
        ties = {i for i, m in cells.items() if m.startswith("TIE")}
        self.levels = [tuple(i for i in level if i not in ties) for level in self.levels]
        self.regs = [i for i, m in cells.items() if m.startswith("DFF")]
        self.logic = [i for level in self.levels for i in level]
        self.pins, self.outputs = defaultdict(dict), defaultdict(list)
        self.drivers = {}
        with (directory / "pins.tsv").open() as f:
            for inst, pin, direction, net in map(str.split, f):
                self.pins[inst][pin] = net
                if direction == "OUTPUT":
                    self.outputs[inst].append(pin)
                    self.drivers[net] = inst, pin
        self.constants = {n for n, (i, _) in self.drivers.items() if i in ties}
        self.inputs = sorted({n for i in self.logic + self.regs for n in self.pins[i].values()
                              if n not in self.drivers or n in self.constants})
        self.nets = self.inputs + [self.pins[i][p] for i in self.regs + self.logic
                                   for p in self.outputs[i]]
        self.net_id = {n: j for j, n in enumerate(self.nets)}
        self.locations = {canonical(i+"/"+p): self.net_id[self.pins[i][p]]
                          for i in self.regs + self.logic for p in self.outputs[i]}
        self.choices = candidates(directory, movable)
        for inst in ties:
            self.choices.pop(inst, None)
        if not self.choices.keys() <= set(self.logic):
            raise ValueError("Non-data cell in sizing choices")
        self.options = {i: self.choices.get(i, [cells[i]]) for i in self.regs + self.logic}
        self.index = {}
        group, offset = [], []
        for j, (inst, opts) in enumerate(self.options.items()):
            self.index[inst] = len(group)
            group.extend([j] * len(opts))
            offset.extend(range(len(opts)))
        self.group = ids(group)
        self.original = tensor([j == 0 for j in offset])
        self.endpoints = [canonical(i + "/D") for i in self.regs]

    def probabilities(self, logits):
        peak = logits.new_full((len(self.options),), -torch.inf)
        peak.scatter_reduce_(0, self.group, logits.detach(), "amax")
        exp = (logits - peak[self.group]).exp()
        total = torch.zeros_like(peak).index_add_(0, self.group, exp)
        return exp / total[self.group]


class Parasitics:
    """Load = wire C + sum(Cin). Delay = wire Elmore + shared resistance @ Cin."""
    def __init__(self, net, corner, lib):
        trees = read_spef(net.directory / f"parasitics_{corner}.spef", net.net_id)
        pins = {(i, p): n for i in net.regs + net.logic for p, n in net.pins[i].items()
                if p != "CLK" and p not in net.outputs[i]}
        self.sink = {canonical(i+"/"+p): j for j, (i, p) in enumerate(pins)}
        self.ports = sorted(s for t in trees.values() for s in t.sinks if ":" not in s)
        for port in self.ports:
            self.sink[port] = len(self.sink)
        expected = defaultdict(set)
        for (i, p), n in pins.items():
            expected[n].add(canonical(i+"/"+p))
        if not expected.keys() <= trees.keys():
            raise ValueError("Missing SPEF on a loaded data net")
        wire_cap, wire_delay = [], [0.] * len(self.sink)
        row, col, shared, drivers = [], [], [], [-1] * len(self.sink)
        for j, n in enumerate(net.nets):
            tree = trees.get(n)
            if tree is None:
                # OpenROAD omits unused outputs, e.g. SN on a half adder.
                if n in expected or n not in net.drivers:
                    raise ValueError(f"Missing SPEF for {n}")
                wire_cap.append(0.)
                continue
            root = canonical("/".join(net.drivers[n])) if n in net.drivers else n
            names = {p: canonical(p) for p in tree.sinks}
            if canonical(tree.root) != root or {s for s in names.values() if "/" in s} != expected[n]:
                raise ValueError(f"SPEF connectivity mismatch for {n}")
            loads = dict.fromkeys(tree.sinks, 0.)
            base, delay = tree.elmore(loads)
            wire_cap.append(base)
            for pin, name in names.items():
                idx = self.sink[name]
                drivers[idx] = j
                wire_delay[idx] = delay[pin]
                loads[pin] = 1.
                _, unit = tree.elmore(loads)
                loads[pin] = 0.
                for other, value in unit.items():
                    if value != delay[other]:
                        row.append(self.sink[names[other]])
                        col.append(idx)
                        shared.append(value - delay[other])
        if -1 in drivers:
            raise ValueError("Unconnected data pin")
        self.drivers, self.row, self.col = ids(drivers), ids(row), ids(col)
        self.shared = tensor(shared)[:, None]
        self.wire_cap = tensor(wire_cap)[:, None]
        self.wire_delay = tensor(wire_delay)[:, None]
        pin_ids, option_ids, caps = [], [], []
        for j, (inst, pin) in enumerate(pins):
            for k, m in enumerate(net.options[inst]):
                pin_ids.append(j)
                option_ids.append(net.index[inst]+k)
                caps.append([lib[m].caps[pin, edge] for edge in ("rise", "fall")])
        self.pin_ids, self.option_ids, self.caps = ids(pin_ids), ids(option_ids), tensor(caps)

    def pin_load(self, prob, late):
        pin_cap = prob.new_zeros((len(self.sink), 2))
        pin_cap.index_add_(0, self.pin_ids, prob[self.option_ids, None] * self.caps[:, :, int(late)])
        return pin_cap

    def evaluate(self, prob, late, override=None):
        pin_cap = self.pin_load(prob, late)
        if override is not None:
            pin_cap = pin_cap.index_copy(0, *override)
        load = self.wire_cap.expand(-1, 2).index_add(0, self.drivers, pin_cap)
        delay = self.wire_delay.expand(-1, 2).index_add(0, self.row, self.shared * pin_cap[self.col])
        return load, delay
