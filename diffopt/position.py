"""Eq. 12 on AES point-to-point register nets. All coordinates are DEF DBU."""
import re
from functools import lru_cache

import torch

from .circuit import ROOT
from .hold import BUFFERS
from .timing import tensor


@lru_cache(maxsize=1)
def pin_centers():
    centers = {}
    for path in (ROOT / "platform/asap7/lef").glob("asap7sc7p5t_28_*_1x_220121a.lef"):
        for block in path.read_text().split("\nMACRO ")[1:]:
            master = block.split()[0]
            for pin in block.split("\n  PIN ")[1:]:
                name = pin.split()[0]
                boxes = [list(map(float, b.split())) for b in
                         re.findall(r"RECT ([.0-9 -]+) ;", pin.split("  END "+name)[0])]
                if boxes:
                    centers[master, name] = tuple(500*(min(b[k] for b in boxes) +
                                                        max(b[k+2] for b in boxes)) for k in (0, 1))
    return centers


def endpoints(net):
    pins = pin_centers()
    cells = {i: (m, int(x), int(y), int(top), orient)
             for i, m, x, y, _, top, orient, _ in
             map(str.split, (net.directory/"cells.tsv").read_text().splitlines())}

    def point(i, pin):
        master, x, y, top, orient = cells[i]
        dx, dy = pins[master, pin]
        if orient not in ("R0", "MX"):
            raise ValueError(f"Unsupported orientation {orient} for {i}")
        return x+dx, y+dy if orient == "R0" else top-dy

    src = tensor([point(*net.drivers[net.pins[i]["D"]]) for i in net.regs])
    dst = tensor([point(i, "D") for i in net.regs])
    widths = {m: int(w) for m, w, _ in map(str.split, (net.directory/"masters.tsv").read_text().splitlines())}
    offsets = tensor([[pins[m, p] for p in ("A", "Y")] for m in BUFFERS])
    offsets -= tensor([[widths[m]/2, 135.] for m in BUFFERS])[:, None, :]
    return src, dst, offsets


def center(src, dst, logits):
    return dst + logits.sigmoid() * (src-dst)


def split(src, dst, offsets, logits, reference=None):
    """Wire length ratios before/after each candidate, relative to original HPWL."""
    xy = center(src, dst, logits)
    length = ((src if reference is None else reference)-dst).abs().sum(1, keepdim=True).clamp_min(270.)
    a = (xy[:, None, :] + offsets[:, 0] - src[:, None, :]).abs().sum(2)
    b = (xy[:, None, :] + offsets[:, 1] - dst[:, None, :]).abs().sum(2)
    return a/length, b/length


def prepare(model):
    model.src_xy, model.dst_xy, model.buf_offsets = endpoints(model.net)
    rc = model.rc
    pins = model.sinks[:model.regs]
    drivers = rc.drivers[pins]
    model.movable = (model.fanout[drivers] == 1).nonzero().flatten()
    model.pos_drivers = drivers[model.movable]
    model.pos_sinks = pins[model.movable]
    diag = rc.row == rc.col
    resistance = rc.shared.new_zeros(len(rc.sink))
    resistance.index_add_(0, rc.row[diag], rc.shared[diag, 0])
    model.branch_r = resistance[pins, None]
    model.branch_c = rc.wire_cap[drivers]
    model.branch_delay = rc.wire_delay[pins]


def xy_shift(shift):
    return shift if shift.ndim == 2 else torch.stack((shift, torch.zeros_like(shift)), 1)


def divide(model, logits, q, late, load, wire, shifts=None):
    """Scale SPEF wire-only delay quadratically and the pin term linearly."""
    src = model.src_xy
    ratio = 1.
    if shifts is not None:
        src = src + xy_shift(shifts[model.reg_src])*54
        old = (model.src_xy-model.dst_xy).abs().sum(1,keepdim=True)
        ratio = 1+((src-model.dst_xy).abs().sum(1,keepdim=True)-old)/(old+540.)
    up, down = split(src, model.dst_xy, model.buf_offsets, logits, model.src_xy)
    c, r, base = model.branch_c, model.branch_r, model.branch_delay
    caps = model.buffer_cap[:, :, int(late)]
    d = model.d_load[:, :, int(late)]
    pre_load = up[..., None]*c[:, None] + caps
    pre_delay = (up.square()*base)[..., None] + (up*r)[..., None]*caps
    post_load = (down*c)[..., None] + d[:, None]
    post_delay = (down.square()*base)[..., None] + (down*r)[..., None]*d[:, None]
    j = model.movable
    def mix(original, ids, choices, direct):
        value = q[:, :1]*direct + (q[:, 1:, None]*choices).sum(1)
        return original.index_copy(0, ids, value[j])
    load = mix(load, model.pos_drivers, pre_load, c*ratio+d)
    wire = mix(wire, model.pos_sinks, pre_delay, base*ratio**2+r*d*ratio)
    fallback = (d[:, None]+.3).expand_as(post_load)
    return load, wire, (fallback.index_copy(0, j, post_load[j]),
                        torch.zeros_like(post_delay).index_copy(0, j, post_delay[j]))
