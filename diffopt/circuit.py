"""Fixed-origin and movable sizing candidates and RC trees from the OpenROAD export."""
import csv
from collections import defaultdict
from fnmatch import fnmatchcase
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
BLOCKED = ("*x1p*_ASAP7*", "*xp*_ASAP7*", "SDF*", "ICG*")


def candidates(directory, movable=False):
    """Single-height equivalents. Movable mode defers row capacity to legalization."""
    groups = {}
    with (ROOT / "evaluator/third_party/displacement/asap7_equivalent_cell_list.csv").open() as f:
        for group in csv.reader(f):
            for master in group:
                groups[master] = group
    sizes = {}
    for line in (directory / "masters.tsv").read_text().splitlines():
        master, w, h = line.split()
        sizes[master] = int(w), int(h)
    right = int((directory / "core.tsv").read_text().split()[2])
    rows = defaultdict(list)
    for line in (directory / "cells.tsv").read_text().splitlines():
        inst, master, x, y, x2, y2, orient, fixed = line.split()
        rows[y].append((int(x), inst, master, int(y2)-int(y), orient, int(fixed)))
    result = {}
    for row in rows.values():
        row.sort()
        for i, (x, inst, master, h, orient, fixed) in enumerate(row):
            if fixed or master not in groups or orient not in ("R0", "MX"):
                continue
            space = (row[i+1][0] if i+1 < len(row) else right) - x
            options = [master]
            for m in groups[master]:
                if m == master or m not in sizes or any(fnmatchcase(m, p) for p in BLOCKED):
                    continue
                width, height = sizes[m]
                if height == h and (movable or width <= space):
                    options.append(m)
            if len(options) > 1:
                result[inst] = options
    return dict(sorted(result.items()))


def write_design(bench, out, choices, decisions):
    """Keep all placement, clock, port and pin data byte-for-byte."""
    if set(decisions) != set(choices):
        raise ValueError("Missing or extra sizing decisions")
    texts = {ext: (bench / f"input.{ext}").read_text() for ext in ("def", "v")}
    changed = {}
    for inst, new in decisions.items():
        if new not in choices[inst]:
            raise ValueError(f"Illegal choice for {inst}: {new}")
        if new != choices[inst][0]:
            changed[inst] = new
    patterns = {"def": r"^[ \t]*-\s+(?P<inst>\S+)\s+(?P<master>\w+)(?=\s)",
                "v": r"^[ \t]*(?P<master>\w+)\s+(?P<inst>\S+?)\s*(?=\()"}
    for ext, pattern in patterns.items():
        seen = set()

        def replace(match):
            inst = match["inst"]
            if inst not in changed:
                return match[0]
            if inst in seen or match["master"] != choices[inst][0]:
                raise ValueError(f"Unexpected {inst} in input.{ext}")
            seen.add(inst)
            offset = match.start("master") - match.start()
            return match[0][:offset] + changed[inst] + match[0][offset + len(match["master"]):]

        texts[ext] = re.sub(pattern, replace, texts[ext], flags=re.M)
        if seen != changed.keys():
            raise ValueError(f"Missing {changed.keys() - seen} in input.{ext}")
    out.mkdir(parents=True, exist_ok=True)
    for ext, data in texts.items():
        (out / f"{bench.name}.{ext}").write_text(data)


class Tree:
    """OpenROAD grounded-cap SPEF, with resistance in kOhm and C in fF."""
    def __init__(self, section):
        self.caps = {}
        self.edges = defaultdict(list)
        self.sinks = []
        self.root = None
        mode = None
        for line in section.splitlines():
            fields = line.split()
            if not fields:
                continue
            if fields[0] in ("*CONN", "*CAP", "*RES"):
                mode = fields[0]
            elif mode == "*CONN":
                kind, pin, direction = fields[:3]
                if (kind, direction) in (("*I", "O"), ("*P", "I")):
                    self.root = pin
                else:
                    self.sinks.append(pin)
            elif mode == "*CAP":
                _, node, value = fields
                self.caps[node] = float(value)
            elif mode == "*RES":
                _, a, b, r = fields
                self.edges[a].append((b, float(r)))
                self.edges[b].append((a, float(r)))

    def elmore(self, loads):
        if not self.root or set(loads) != set(self.sinks):
            raise ValueError(f"Incomplete SPEF loads for {self.root}")
        order = [self.root]
        parent = {self.root: (None, 0)}
        for node in order:
            for child, r in self.edges[node]:
                if child == parent[node][0]:
                    continue
                if child in parent:
                    raise ValueError("Expected RC tree, found cycle")
                parent[child] = (node, r)
                order.append(child)
        if not (set(self.edges) | set(self.caps) | set(loads)) <= set(parent):
            raise ValueError("Disconnected SPEF net")
        cap = {n: self.caps.get(n, 0.) + loads.get(n, 0.) for n in order}
        for n in reversed(order[1:]):
            p, _ = parent[n]
            cap[p] = cap[p] + cap[n]
        delay = {self.root: 0.}
        for n in order[1:]:
            p, r = parent[n]
            delay[n] = delay[p] + r * cap[n]
        return cap[self.root], {n: delay[n] for n in self.sinks}


def read_spef(path, nets):
    header, *sections = path.read_text().split("*D_NET ")
    if not all(unit in header for unit in ("*C_UNIT 1 FF", "*R_UNIT 1 KOHM", "PIN_CAP NONE")):
        raise ValueError("Unexpected SPEF units or pin cap mode")
    return {s.split()[0]: Tree(s.split("*END")[0]) for s in sections if s.split()[0] in nets}
