"""Single-clock boundaries and differentiable STA for AES and JPEG."""
from dataclasses import dataclass
import re

import torch

from .circuit import ROOT
from .liberty import library
from . import position, movement, steiner
from .hold import BUFFER, BUFFERS
from .network import Parasitics, canonical, ids
from .propagate import Level, TableBank, wire_slew
from .timing import EDGES, tensor


@dataclass
class Result:
    arrival: torch.Tensor
    slew: torch.Tensor
    slack: torch.Tensor
    load: torch.Tensor
    wire: torch.Tensor
    sink_slew: torch.Tensor = None

    def metrics(self):
        neg = self.slack.clamp_max(0.)
        return torch.stack((neg.amin(), neg.sum()))


class Clocks:
    def __init__(self, net, corner, sta_mode="auto"):
        if sta_mode == "auto":
            sta_mode = "compact" if net.design == "jpeg" else "crpr"
        if sta_mode not in ("compact", "crpr"):
            raise ValueError(f"Unknown STA mode {sta_mode}")
        if net.design == "jpeg" and sta_mode == "crpr":
            raise ValueError("JPEG export lacks clock buffer arrivals for CRPR")
        self.sta_mode = sta_mode
        # Read the scalar parameters in the released SDC. This is not
        # intended to interpret arbitrary Tcl constraints.
        text = (ROOT / f"benchmarks/{net.design}/sdc/{corner}.sdc").read_text()
        def value(cmd):
            return float(re.search(rf"^{cmd} ([0-9.]+)", text, re.M)[1])
        self.period = value("set clk_period")
        self.io = .2*self.period if net.design == "jpeg" else value("set clk_io_pct") * self.period
        self.latency = 0. if net.design == "jpeg" else value("set_clock_latency")
        self.setup = value("set_clock_uncertainty -setup")
        self.hold = value("set_clock_uncertainty -hold")
        by_pin = {}
        with (net.directory / f"{corner}_clocks.tsv").open() as f:
            for pin, mode, rf, a, s in map(str.split, f):
                if rf == "rise":
                    by_pin[pin, mode] = (float(a), float(s))
        self.boundary = {mode: tensor([by_pin[canonical(i+"/CLK"), mode] for i in net.regs])
                         for mode in ("max", "min")}
        if net.design == "jpeg":
            self.latency = self.boundary["max"][:, 0].median().item()
        if sta_mode == "compact":
            # Keep one rise/fall pair per net. Fit endpoint corrections only
            # after the selected wire model has been installed.
            return
        # For each launch/capture register pair store late-early spread at
        # their last shared clock buffer. Virtual IO paths have no common path.
        branches = {}
        for j, inst in enumerate(net.regs):
            n = net.pins[inst]["CLK"]
            while n in net.drivers:
                buf, pin = net.drivers[n]
                branches.setdefault(canonical(buf+"/"+pin), []).append(j)
                n = net.pins[buf]["A"]
        count = len(net.regs)
        crpr = torch.zeros((count, count), dtype=torch.float64)
        for pin, group in sorted(branches.items(), key=lambda pair: -len(pair[1])):
            idx = ids(group)
            crpr[idx[:, None], idx] = by_pin[pin, "max"][0] - by_pin[pin, "min"][0]
        # Registers on the same leaf share a correction vector. Carry a
        # separate arrival for each distinct capture class before merging paths.
        # Column zero is uncorrected and is also used by output ports.
        classes, mapping = torch.unique(crpr.T, dim=0, return_inverse=True)
        self.correction = torch.cat([crpr.new_zeros((count, 1)), classes.T], 1)
        self.capture_class = mapping + 1


class AES:
    def __init__(self, net, corner, sta_mode="auto"):
        self.net, self.corner = net, corner
        self.constant_inputs = ids([j for j, pin in enumerate(net.inputs) if pin in net.constants])
        self.slack_offset = {}
        self.clock = Clocks(net, corner, sta_mode)
        lib = library(corner, set(BUFFERS) | {m for opts in net.options.values() for m in opts})
        self.leakage = tensor([lib[m].leakage for opts in net.options.values() for m in opts])
        limits = [(net.net_id[net.pins[i][pin]], net.index[i]+k, lib[m].max_cap[pin])
                  for i, opts in net.options.items() for pin in net.outputs[i]
                  for k, m in enumerate(opts) if pin in lib[m].max_cap]
        rows, cols, caps = zip(*limits)
        self.cap_rows, self.cap_cols, self.cap_limits = ids(rows), ids(cols), tensor(caps)
        self.rc = Parasitics(net, corner, lib)
        self.endpoints = net.endpoints + self.rc.ports
        self.sinks = ids([self.rc.sink[p] for p in self.endpoints])
        self.bank = TableBank()
        self.levels = [Level(level, net, lib, self.rc, self.bank) for level in net.levels]
        self.regs = len(net.regs)
        self.launch = {}
        self.check = {}
        for table in ("delay", "slew", "setup", "hold"):
            rows = []
            for inst in net.regs:
                arcs = lib[net.options[inst][0]].arcs
                for rf in EDGES:
                    if table in ("delay", "slew"):
                        arc = arcs["QN", "CLK", "rising_edge", None]
                        key = "cell_"+rf if table == "delay" else rf+"_transition"
                    else:
                        arc = arcs["D", "CLK", table+"_rising", None]
                        key = rf+"_constraint"
                    rows.append(self.bank.add(arc[key]))
            if table in ("delay", "slew"):
                self.launch[table] = ids(rows)
            else:
                self.check[table] = ids(rows)
        buf = lib[BUFFER].arcs["Y", "A", "combinational", "positive_unate"]
        self.buf_rows = ids([self.bank.add(buf["cell_"+rf]) for rf in EDGES] * self.regs)
        self.d_load = tensor([[lib[net.options[i][0]].caps["D", rf] for rf in EDGES]
                              for i in net.regs])
        arcs = [lib[m].arcs["Y", "A", "combinational", "positive_unate"] for m in BUFFERS]
        self.buffer_cap = tensor([[lib[m].caps["A", rf] for rf in EDGES] for m in BUFFERS])
        self.buffer_leakage = tensor([lib[m].leakage for m in BUFFERS])
        self.buffer_delay = ids([self.bank.add(a["cell_"+rf]) for a in arcs for rf in EDGES] * self.regs)
        self.buffer_slew = ids([self.bank.add(a[rf+"_transition"]) for a in arcs for rf in EDGES] * self.regs)
        self.bank.compile()
        self.fanout = torch.bincount(self.rc.drivers, minlength=len(net.nets)).clamp_min(1)

    def to(self, device, dtype=None):
        """Move compiled tensors in place. Move all corners sharing this net together."""
        def move(value):
            return value.to(device=device, dtype=dtype if value.is_floating_point() else None)
        for obj in (self, self.net, self.clock, self.rc, self.bank.lut, *self.levels):
            for key, value in vars(obj).items():
                if isinstance(value, torch.Tensor):
                    setattr(obj, key, move(value))
        for mapping in (self.clock.boundary, self.launch, self.check, self.slack_offset):
            for key, value in mapping.items():
                mapping[key] = move(value)
        return self

    def _start(self, load, mode):
        clk = self.clock
        time, slew = clk.boundary[mode].T
        n = len(self.net.inputs)
        args = slew.repeat_interleave(2), load[n:n+self.regs].flatten()
        cq = self.bank.lookup(self.launch["delay"], *args)
        q_slew = self.bank.lookup(self.launch["slew"], *args)
        pi = time.new_full((2*n,), clk.latency + clk.io)
        if self.net.design == "jpeg":
            if mode == "min":
                pi.fill_(1e6)  # No input minimum delay constraint.
            else:
                pi.view(-1, 2)[self.constant_inputs] = -1e6
        launch = (time.repeat_interleave(2)+cq)[:, None]
        if clk.sta_mode == "compact":
            return torch.cat((pi[:, None], launch)), torch.cat((torch.zeros_like(pi), q_slew))
        sign = -1 if mode == "max" else 1
        corrected = launch + sign * clk.correction.repeat_interleave(2, dim=0)
        return (torch.cat([pi[:, None].expand(-1, corrected.size(1)), corrected]),
                torch.cat([torch.zeros_like(pi), q_slew]))

    def buffer_load(self, q, late):
        # Expected capacitance seen by the upstream SPEF tree, paper Eq. 14.
        caps = self.buffer_cap[:, :, int(late)]
        return q[:, :1] * self.d_load[:, :, int(late)] + q[:, 1:] @ caps

    def buffer_path(self, q, edge, late, branch=None):
        inputs = edge[:, None, :].expand(-1, len(BUFFERS), -1)
        if branch is None:
            load = (self.d_load[:, None, :, int(late)] + .3).expand_as(inputs)
            delay = torch.zeros_like(load)
        else:
            load, delay = branch
        def lookup(rows):
            return self.bank.lookup(rows, inputs.flatten(), load.flatten()).view_as(inputs)
        def expected(values):
            return (q[:, 1:, None] * values).sum(1)
        extra = expected(lookup(self.buffer_delay) + delay)
        slew = expected(wire_slew(lookup(self.buffer_slew), delay))
        return extra, q[:, :1] * edge + slew

    def _slacks(self, arrival, slew, wire, late, buffers=None, branch=None, sink_slew=None):
        clk, n = self.clock, self.regs
        drivers = self.rc.drivers[self.sinks]
        if clk.sta_mode == "compact":
            data = arrival[drivers, :, 0]
        else:
            data = torch.cat([arrival[drivers[:n], :, clk.capture_class],
                              arrival[drivers[n:], :, 0]])
        data = data + wire[self.sinks]
        edge = wire_slew(slew[drivers[:n]], wire[self.sinks[:n]])
        if sink_slew is not None:
            edge = sink_slew[self.sinks[:n]]
        if buffers is not None:
            delay, edge = self.buffer_path(buffers, edge, late, branch)
            data = torch.cat((data[:n] + delay, data[n:]))
        capture, transition = clk.boundary["min" if late else "max"].T
        margin = self.bank.lookup(self.check["setup" if late else "hold"],
                                  edge.flatten(), transition.repeat_interleave(2)).view(n, 2)
        if late:
            reg = capture[:, None] + clk.period - clk.setup - data[:n]
            port = clk.latency + clk.period - clk.io - clk.setup - data[n:]
        else:
            reg = data[:n] - capture[:, None] - clk.hold
            port = data[n:] - (clk.latency - clk.io + clk.hold)
        return torch.cat([reg - margin, port]).amin(1)

    @torch.no_grad()
    def calibrate_endpoints(self):
        """Fit fixed endpoint corrections from the initial routed design."""
        self.slack_offset.clear()
        for mode in ("max", "min"):
            path = self.net.directory / f"{self.corner}_{mode}_slack.tsv"
            refs = {}
            for line in path.read_text().splitlines():
                pin, slack = line.split()
                refs[pin] = min(refs.get(pin, float("inf")), float(slack))
            pins = [canonical(pin) for pin in self.endpoints]
            required = pins[:self.regs] if self.net.design == "jpeg" and mode == "min" else pins
            missing = set(required) - refs.keys()
            if missing:
                raise ValueError(f"Missing {mode} slack for {len(missing)} endpoints: {min(missing)}")
            # Async control pins are electrical loads only. Reject a baseline
            # with negative slack on a check outside the optimized set.
            omitted = refs.keys() - set(required)
            if any(refs[pin] < 0 for pin in omitted):
                raise ValueError(f"Unmodeled {mode} timing violation")
            initial = self.evaluate(self.net.original, mode).slack
            target = initial.new_tensor([refs.get(pin, 1e6) for pin in pins])
            self.slack_offset[mode] = target - initial
            print(self.corner, mode, len(required), "endpoints, WNS/TNS (ps)",
                  target.min().item(), target.clamp_max(0).sum().item())

    def calibrate_slew(self, initial):
        if self.net.design == "jpeg":
            self.slew_offset = torch.zeros_like(initial.slew)
            return
        # Preserve the change predicted by the model relative to routed OpenSTA.
        path = self.net.directory / f"{self.corner}_reference.tsv"
        reference = initial.slew.clone()
        with path.open() as f:
            samples = [(self.net.locations[name], EDGES.index(edge), float(value))
                       for name, mode, edge, _, value in map(str.split, f) if mode == "max"]
        rows, cols, values = zip(*samples)
        reference[ids(rows), ids(cols)] = reference.new_tensor(values)
        self.slew_offset = reference - initial.slew

    def violations(self, prob, result):
        # ASAP7 default maximum transition is 320 ps at all three corners.
        drivers = (result.slew + self.slew_offset).clamp_min(1e-6)
        edge = wire_slew(drivers[self.rc.drivers], result.wire)
        if getattr(result, "sink_slew", None) is not None:
            edge = result.sink_slew
        slew = (torch.cat((edge, drivers)).amax(1) - 320.).relu().sum()
        worst = result.load.amax(1)
        cap = (prob[self.cap_cols] * (worst[self.cap_rows] - self.cap_limits).relu()).sum()
        return torch.stack((slew, cap))

    def evaluate(self, prob, mode, tau=0., shielding=True, buffers=None, positions=None, shifts=None):
        if mode not in ("max", "min"):
            raise ValueError(mode)
        late = mode == "max"
        flow = None
        branch = None
        if hasattr(self, "forest"):
            if buffers is None:
                buffers = prob.new_zeros((self.forest.count,3))
                buffers[:,0] = 1.
            if positions is None:
                positions = prob.new_zeros((self.forest.count,2))
            flow = steiner.Flow(self.forest,self,prob,late,buffers,positions,shifts)
            load,wire = flow.load,flow.wire
            buffers = None
        else:
            override = None if buffers is None else (self.sinks[:self.regs], self.buffer_load(buffers, late))
            load, wire = self.rc.evaluate(prob, late, override)
            if shifts is not None:
                load, wire = movement.adjust(self, shifts, load, wire)
            if positions is not None:
                load, wire, branch = position.divide(self, positions, buffers, late, load, wire, shifts)
        # A lumped load overestimates gate delay on high-RC branches. Use
        # a bounded, empirical first-order correction for the routed AES model.
        mean = torch.zeros_like(load).index_add_(0, self.rc.drivers, wire)
        mean = (mean / self.fanout[:, None]).flatten()

        def corrected(block, start):
            if not shielding:
                return block
            a, s = block
            shift = torch.minimum(0.5 * mean[start:start+len(a)], 0.35 * s.clamp_min(0))
            return a - shift[:, None], s

        state = corrected(self._start(load, mode), 0)
        for stage,level in enumerate(self.levels):
            if flow:
                flow.propagate(stage,state[1].view(-1,2))
                wire = flow.sink_delay
            start = len(state[0])
            local = load.flatten()[start:start+level.count]
            block = level.evaluate(self.bank, prob, local, wire.flatten(), state, late, tau,
                                   flow.sink_slew if flow else None)
            state = tuple(torch.cat([a, b]) for a, b in zip(state, corrected(block, start)))
        arrival, slew = state[0].view(len(load), 2, -1), state[1].view(-1, 2)
        edges = None
        if flow:
            flow.propagate(len(self.levels),slew)
            wire = flow.sink_delay
            edges = wire_slew(slew[self.rc.drivers].clamp_min(1e-9),wire)
            edges = edges.index_copy(0,self.forest.sink,flow.sink_slew[self.forest.sink])
        slack = self._slacks(arrival, slew, wire, late, buffers, branch, edges)
        if mode in self.slack_offset:
            slack = slack + self.slack_offset[mode]
        return Result(arrival[:, :, 0], slew, slack, load, wire, edges)
