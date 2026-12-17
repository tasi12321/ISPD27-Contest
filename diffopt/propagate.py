"""Batched level-by-level rise/fall propagation on a CPU or CUDA timing graph."""
import math

import torch

from .liberty import LUT
from .network import canonical, ids
from .timing import EDGES, transitions


def segmented(values, group, count, late, tau=0.):
    """Hard or log-sum-exp min/max on disjoint, nonempty groups."""
    sign = 1 if late else -1
    signed = values * sign
    index = group if values.ndim == 1 else group[:, None].expand_as(values)
    peak = signed.new_full((count, *values.shape[1:]), -torch.inf)
    peak.scatter_reduce_(0, index, signed, "amax")
    if not tau:
        return peak * sign
    offset = peak.detach()
    terms = ((signed - offset[group]) / tau).exp()
    total = torch.zeros_like(offset).index_add_(0, group, terms)
    return sign * (offset + tau * total.log())


def wire_slew(slew, delay):
    return torch.hypot(slew, math.log(9) * delay)


class TableBank:
    """Index shared grids by arc and polarity instead of copying them per instance."""
    def __init__(self):
        self.fused = False
        self.tables = []
        self.index = {}

    def add(self, table):
        k = id(table)
        if k not in self.index:
            self.index[k] = len(self.tables)
            self.tables.append(table)
        return self.index[k]

    def compile(self):
        self.lut = LUT(self.tables)

    def lookup(self, rows, slew, load):
        lut = self.lut
        if self.fused and rows.numel():
            if rows.shape != slew.shape or rows.shape != load.shape:
                raise ValueError("Cell LUT inputs must have identical shapes")
            from .branch_cuda import CellLookup
            return CellLookup.apply(rows, slew, load, lut)
        i, u = lut.interval(lut.x[rows], slew)
        j, v = lut.interval(lut.y[rows], load)
        z = lut.z
        return torch.lerp(torch.lerp(z[rows, i, j], z[rows, i, j+1], v),
                          torch.lerp(z[rows, i+1, j], z[rows, i+1, j+1], v), u)


class Level:
    """Map each conditional LUT to a candidate, timing arc and output transition."""
    def __init__(self, level, net, lib, rc, bank):
        src, dst, choice, arc, condition, delay, slew = [], [], [], [], [], [], []
        output = 0
        for inst in level:
            masters = net.options[inst]
            arcs = lib[masters[0]].arcs
            for pin in net.outputs[inst]:
                for term in lib[masters[0]].caps:
                    name, edge = term
                    if edge != "rise":
                        continue
                    sink = rc.sink[canonical(inst + "/" + name)]
                    for key, incoming, outgoing in transitions(arcs, name, pin):
                        src.append(2 * sink + EDGES.index(incoming))
                        dst.append(2 * output + EDGES.index(outgoing))
                        for k, master in enumerate(masters):
                            choice.append(net.index[inst] + k)
                            arc.append(len(src)-1)
                            cell = lib[master]
                            variants = cell.conditional.get(key) or [cell.arcs[key]]
                            for table in variants:
                                condition.append(len(choice)-1)
                                delay.append(bank.add(table["cell_" + outgoing]))
                                slew.append(bank.add(table[outgoing + "_transition"]))
                output += 1
        self.count = 2 * output
        if set(dst) != set(range(self.count)):
            raise ValueError("Undriven output transition")
        self.src, self.dst, self.choice = ids(src), ids(dst), ids(choice)
        self.arc, self.condition = ids(arc), ids(condition)
        self.delay, self.slew = ids(delay), ids(slew)
        self.driver = 2 * rc.drivers[self.src // 2] + self.src % 2


    def evaluate(self, bank, prob, load, wire, state, late, tau, sink_slew=None):
        arrival, slew = state
        delay_in = wire[self.src]
        a = arrival[self.driver] + delay_in[:, None]
        s = (wire_slew(slew[self.driver], delay_in) if sink_slew is None
             else sink_slew.flatten()[self.src])
        which = self.arc[self.condition]
        x, y = s[which], load[self.dst[which]]
        weights = prob[self.choice]

        def expected(rows):
            values = bank.lookup(rows, x, y)
            worst = segmented(values, self.condition, len(weights), late)
            return a.new_zeros(len(a)).index_add_(0, self.arc, weights * worst)

        times = a + expected(self.delay)[:, None]
        slews = expected(self.slew)
        return (segmented(times, self.dst, self.count, late, tau),
                segmented(slews, self.dst, self.count, late, tau))
