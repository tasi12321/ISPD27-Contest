"""Reader for the distributed ASAP7 NLDM tables (ps, fF, pW)."""
import gzip
import re
from dataclasses import dataclass
import torch
from .circuit import ROOT


def groups(text, kind):
    # ASAP7 uses a consistent indentation level for matching braces.
    pattern = rf"^( *){kind} *\(([^)]*)\) *\{{\n(.*?)^\1\}}"
    for m in re.finditer(pattern, text, re.M | re.S):
        yield m[2].strip(), m[3]


def attr(body, key):
    match = re.search(rf"^ *{key} *: *([^;]+);", body, re.M)
    if not match:
        raise ValueError(f"Missing {key}")
    return match[1].strip('" ')


def numbers(body, key):
    seq = re.search(rf"\b{key} *\((.*?)\);", body, re.S)[1]
    return [float(v) for v in re.findall(r"[-+]?(?:\d*\.)?\d+(?:[Ee][-+]?\d+)?", seq)]


@dataclass
class Cell:
    caps: dict
    arcs: dict
    leakage: float
    conditional: dict
    max_cap: dict

    @classmethod
    def parse(cls, body):
        caps, arcs, conditional = {}, {}, {}
        max_cap = {}
        for pin, block in groups(body, "pin"):
            if attr(block, "direction") == "input":
                for rf in ("rise", "fall"):
                    caps[pin, rf] = numbers(block, rf + "_capacitance_range")
            elif "max_capacitance :" in block:
                max_cap[pin] = float(attr(block, "max_capacitance"))
            for _, arc in groups(block, "timing"):
                kind = attr(arc, "timing_type")
                if kind not in ("combinational", "rising_edge", "setup_rising", "hold_rising"):
                    continue
                sense = attr(arc, "timing_sense") if kind == "combinational" else None
                key = (pin, attr(arc, "related_pin"), kind, sense)
                tables = {}
                for rf in ("rise", "fall"):
                    for name in ("cell_"+rf, rf+"_transition", rf+"_constraint"):
                        for _, table in groups(arc, name):
                            tables[name] = tuple(numbers(table, k) for k in ("index_1", "index_2", "values"))
                if "when :" in arc:
                    conditional.setdefault(key, []).append(tables)
                else:
                    if key in arcs:
                        raise ValueError(f"Duplicate unconditional timing arc {key}")
                    arcs[key] = tables
        for key, variants in conditional.items():
            arcs.setdefault(key, variants[0])
        leakage = sum(float(attr(b, "value")) for _, b in groups(body, "leakage_power")
                      if "when :" not in b)
        return cls(caps, arcs, leakage, conditional, max_cap)


def library(corner, needed):
    libs = ROOT / "platform/asap7"
    line = next(s for s in (libs / "util/libraries.tcl").read_text().splitlines()
                if s.startswith(f"set corner_libs({corner}) "))
    cells = {}
    for file in re.findall(r"lib/NLDM/[^\]]+", line):
        if "_SEQ_" in file:
            vt = file.split("_SEQ_")[1].split("VT_")[0]
            if not any(m.startswith("DFF") and m.endswith("_" + vt) for m in needed):
                continue
        opener = gzip.open if file.endswith(".gz") else open
        with opener(libs / file, "rt") as f:
            text = f.read()
        if 'time_unit : "1ps"' not in text or 'capacitive_load_unit (1,ff)' not in text:
            raise ValueError(f"Unsupported units in {file}")
        for name, body in groups(text, "cell"):
            if name in needed:
                cells[name] = Cell.parse(body)
    if needed - cells.keys():
        raise ValueError(f"Missing cells {needed - cells.keys()}")
    return cells


class LUT:
    """Batch of NLDM grids, with linear extrapolation beyond the edge intervals."""
    def __init__(self, tables):
        x, y, z = (torch.tensor(t, dtype=torch.float64) for t in zip(*tables))
        self.x, self.y = x, y
        self.z = z.reshape(len(x), x.shape[1], y.shape[1])
        self.ids = torch.arange(len(x))

    @staticmethod
    def interval(grid, value):
        i = ((grid <= value[..., None]).sum(-1) - 1).clamp(0, grid.size(-1)-2)
        rows = torch.arange(len(grid), device=grid.device)
        a, b = grid[rows, i], grid[rows, i+1]
        return i, (value-a)/(b-a)

    def __call__(self, slew, load):
        i, u = self.interval(self.x, slew)
        j, v = self.interval(self.y, load)
        z, k = self.z, self.ids
        return torch.lerp(torch.lerp(z[k,i,j], z[k,i,j+1], v),
                          torch.lerp(z[k,i+1,j], z[k,i+1,j+1], v), u)
