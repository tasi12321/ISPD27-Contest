"""Build and check combinational levels from an OpenDB export."""
import argparse
from collections import defaultdict
from graphlib import TopologicalSorter
import json
from pathlib import Path
from .circuit import candidates


def levelize(directory):
    with (directory / "cells.tsv").open() as f:
        cells = {inst: master for inst, master, *_ in map(str.split, f)}
    drivers, inputs = {}, defaultdict(list)
    registers = {i for i, m in cells.items() if m.startswith("DFF")}
    macros = {i for i, m in cells.items() if m.startswith("ht_asap7_nyuzi_")}
    nets, stack = set(), []
    with (directory / "pins.tsv").open() as f:
        for line in f:
            inst, pin, direction, net = line.split()
            nets.add(net)
            if direction == "OUTPUT":
                if net in drivers:
                    raise ValueError(f"Multiple drivers on {net}")
                drivers[net] = inst
            elif direction == "INPUT":
                inputs[inst].append(net)
                if (inst in registers and pin == "CLK") or (inst in macros and pin.endswith("_clk")):
                    stack.append(net)
            else:
                raise ValueError(f"Unsupported {direction} on {inst}/{pin}")

    # Nyuzi RAMs have registered read ports and distinct read/write clocks.
    # Cut the sequential boundary, and trace clock cones back from CLK pins.
    clocks = set()
    while stack:
        driver = drivers.get(stack.pop())
        if driver and driver not in clocks and driver not in registers and driver not in macros:
            clocks.add(driver)
            stack.extend(inputs[driver])
    logic = set(drivers.values()) - registers - clocks - macros
    parents = {i: {drivers[net] for net in inputs[i] if drivers.get(net) in logic}
               for i in sorted(logic)}
    graph = TopologicalSorter(parents)
    graph.prepare()
    levels = []
    while graph.is_active():
        ready = graph.get_ready()
        levels.append(ready)
        graph.done(*ready)
    options = candidates(directory)
    if not options.keys() <= logic:
        raise ValueError("Non-data cells in sizing candidates")
    summary = dict(instances=len(cells), nets=len(nets), registers=len(registers),
                   clock_drivers=len(clocks), logic=len(logic), levels=len(levels),
                   resizable=len(options), choices=sum(map(len, options.values())))
    if macros:
        summary["macros"] = len(macros)
    return levels, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    args = parser.parse_args()
    print(json.dumps(levelize(args.export)[1], indent=2))
