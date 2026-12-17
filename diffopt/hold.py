"""Optional AES register-input hold repair on the frozen sizing checkpoint."""
from collections import defaultdict
import re

import torch

from .propagate import wire_slew

BUFFER = "BUFx2_ASAP7_75t_R"
BUFFERS = (BUFFER, "BUFx3_ASAP7_75t_R")


@torch.no_grad()
def select(net, models, p):
    """Compare bypass and buffer costs independently at each D pin."""
    gain = p.new_zeros(len(net.regs))
    for model in models:
        pins = model.sinks[:model.regs]
        for mode in ("min", "max"):
            r = model.evaluate(p, mode)
            edge = wire_slew(r.slew[model.rc.drivers[pins]], r.wire[pins])
            # Keep the original upstream RC. Approximate the short output stub
            # by 0.3 fF in addition to the actual flop input capacitance.
            load = model.d_load[:, :, int(mode == "max")] + .3
            delay = model.bank.lookup(model.buf_rows, edge.flatten(), load.flatten()).view(-1, 2)
            slack = r.slack[:model.regs]
            if mode == "min":
                gain += (-6.-slack).relu() - (-6.-slack-delay.amin(1)).relu()
            else:
                gain -= .02 * ((delay.amax(1)-slack).relu() - (-slack).relu())
    order = torch.argsort(gain, descending=True)
    return [net.regs[j] for j in order[gain[order] > .5].tolist()]


def sites(directory, selected, targets, masters=None, centers=None, moves=None):
    """Allocate disjoint row gaps after sizing. Coordinates are in DEF units."""
    sizes = {m: int(w) for m, w, h in map(str.split, (directory/'masters.tsv').read_text().splitlines())}
    rows = defaultdict(list)
    origins = {}
    for line in (directory/'cells.tsv').read_text().splitlines():
        name, master, x, y, *_ = line.split()
        x, y = int(x), int(y)
        if moves:
            move = moves.get(name, x)
            x, y = move[:2] if isinstance(move, tuple) else (move, y)
        origins[name] = x, y
        rows[y].append((x, x+sizes[selected.get(name, master)]))
    minimum = min(sizes[m] for m in BUFFERS if m in sizes)
    gaps = []
    for y, cells in sorted(rows.items()):
        cells.sort()
        for (_, left), (right, _) in zip(cells, cells[1:]):
            if left+minimum <= right:
                gaps.append((left, right, y))
    bottom = min(rows)
    for name in targets:
        x0, y0 = origins.get(name, (None, None))
        if not gaps:
            break
        width = sizes[masters[name] if masters else BUFFER]
        if centers and name in centers:
            cx, cy = centers[name]
            x0 = round((cx-width/2)/54)*54
            y0 = round(cy-135)
        if x0 is None:
            raise ValueError(f"Missing site target {name}")
        if not any(b-a >= width for a, b, _ in gaps):
            continue
        dist, x, y, j = min((abs(x0-x)+abs(y0-y), x, y, j)
                            for j, (left, right, y) in enumerate(gaps) if right-left >= width
                            for x in [min(max(x0, left), right-width)])
        if dist > 2700:
            continue
        left, right, _ = gaps.pop(j)
        for a, b in ((left, x), (x+width, right)):
            if b-a >= minimum:
                gaps.append((a, b, y))
        yield name, x, y, ("FS" if (y-bottom)//270 % 2 else "N")


def insert(net, output, selected, targets, masters=None, centers=None, moves=None):
    placements = list(sites(net.directory, selected, targets, masters, centers, moves))
    if not placements:
        return []
    design, verilog = output/f"{net.design}.def", output/f"{net.design}.v"
    d, v = design.read_text(), verilog.read_text()
    cells, nets, wires, buffers = [], [], [], []
    for j, (reg, x, y, orient) in enumerate(placements):
        inst, wire = f"diff_hold_{j}", f"diff_data_{j}"
        master = masters[reg] if masters else BUFFER
        old = net.pins[reg]["D"]
        if not re.fullmatch(r'\w+', old):
            raise ValueError(f"Unsupported AES net {old}")
        pin = f"( {reg} D )"
        if d.count(pin) != 1:
            raise ValueError(pin)
        d = d.replace(pin, f"( {inst} A )")
        cells.append(f"    - {inst} {master} + PLACED ( {x} {y} ) {orient} ;")
        nets.append(f"    - {wire} {pin} ( {inst} Y ) + USE SIGNAL ;")
        for rail in ("VDD", "VSS"):
            token = f"( PIN {rail} )"
            d = d.replace(token, f"{token} ( {inst} {rail} )", 1)
        token = f".D({old})"
        if v.count(token) != 1:
            raise ValueError(token)
        v = v.replace(token, f".D({wire})")
        wires.append(f" wire {wire};")
        buffers.append(f" {master} {inst} (.A({old}), .Y({wire}));")
    for section, lines in (("COMPONENTS", cells), ("NETS", nets)):
        d, count = re.subn(rf"^{section} (\d+) ;", lambda m: f"{section} {int(m[1])+len(lines)} ;",
                           d, flags=re.M)
        if count != 1:
            raise ValueError(section)
        d = d.replace("END "+section, "\n".join(lines)+"\nEND "+section)
    v = v.replace(" wire ", "\n".join(wires)+"\n wire ", 1)
    v = v.replace("endmodule", "\n".join(buffers)+"\nendmodule")
    design.write_text(d)
    verilog.write_text(v)
    return placements
