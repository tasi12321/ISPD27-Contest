"""Fused float32/float64 Steiner edge timing. Imported only by the CUDA fast path."""
import os
from pathlib import Path

import torch

# Triton's default assembler can target a newer driver than this PyTorch build.
_ptxas = Path(torch.__file__).parent/"bin/ptxas"
if _ptxas.is_file():
    os.environ.setdefault("TRITON_PTXAS_PATH", str(_ptxas))

import triton
import triton.language as tl


@triton.jit
def _interval(Grid, row, x, N: tl.constexpr):
    # Select the boundary interval for extrapolation, just like liberty.LUT.
    i = row * 0
    for k in tl.static_range(1, N-1):
        i += (tl.load(Grid + row*N + k) <= x).to(tl.int32)
    a = tl.load(Grid + row*N + i)
    width = tl.load(Grid + row*N + i + 1) - a
    return i, (x-a)/width, width


@triton.jit
def _lookup(X, Y, Z, row, x, y, NX: tl.constexpr, NY: tl.constexpr):
    i,u,dx = _interval(X,row,x,NX)
    j,v,dy = _interval(Y,row,y,NY)
    z = Z + (row*NX + i)*NY + j
    a,b = tl.load(z), tl.load(z+1)
    c,d = tl.load(z+NY), tl.load(z+NY+1)
    lo,hi = a + (b-a)*v, c + (d-c)*v
    return (lo + (hi-lo)*u, (hi-lo)/dx, ((1.-u)*(b-a)+u*(d-c))/dy)


@triton.jit(do_not_specialize=["n"])
def _edge(P, A, Parent, Out, X, Y, Z, G, DA, DP, n,
          NX: tl.constexpr, NY: tl.constexpr, ROOT: tl.constexpr,
          BACK: tl.constexpr, BLOCK: tl.constexpr):
    # Each lane processes a rise or fall edge. P is the previous depth,
    # or the driving cell slew for the first depth.
    k = tl.program_id(0)*BLOCK + tl.arange(0, BLOCK)
    mask = k < 2*n
    j,rf = k//2,k%2
    parent = tl.load(Parent+j,mask,0)
    if ROOT:
        src = parent*2+rf
    else:
        src = parent*4+2+rf
    raw = tl.load(P+src,mask,0.)
    eps = tl.full((BLOCK,),1.e-9,raw.dtype)
    l = tl.full((BLOCK,),2.1972245773362196,raw.dtype)
    s = tl.maximum(raw,eps)
    a = j*17
    direct = tl.load(A+a+rf,mask,0.)
    bypass = tl.load(A+a+14,mask,0.)
    sd = tl.sqrt(s*s+(l*direct)*(l*direct))
    if BACK:
        gd = tl.load(G+4*j+rf,mask,0.)
        gs = tl.load(G+4*j+2+rf,mask,0.)
        ds = gs*bypass*s/sd
        tl.store(DA+a+rf,bypass*(gd+gs*l*l*direct/sd),mask)
        tl.atomic_add(DA+a+14,gd*direct+gs*sd,mask,sem="relaxed")
    else:
        arrival = bypass*direct
        transition = bypass*sd
    for b in tl.static_range(2):
        r = b*2+rf
        up = tl.load(A+a+2+r,mask,0.)
        down = tl.load(A+a+6+r,mask,0.)
        load = tl.load(A+a+10+r,mask,0.)
        q = tl.load(A+a+15+b,mask,0.)
        x = tl.sqrt(s*s+(l*up)*(l*up))
        delay,dx,dy = _lookup(X,Y,Z,r,x,load,NX,NY)
        t,tx,ty = _lookup(X,Y,Z,r+4,x,load,NX,NY)
        st = tl.maximum(t,eps)
        y = tl.sqrt(st*st+(l*down)*(l*down))
        step = up+delay+down
        if BACK:
            gt = tl.where(t>=eps,gs*st/y,0.)
            gx = q*(gd*dx+gt*tx)
            ds += gx*s/x
            tl.store(DA+a+2+r,gd*q+gx*l*l*up/x,mask)
            tl.store(DA+a+6+r,q*(gd+gs*l*l*down/y),mask)
            tl.store(DA+a+10+r,q*(gd*dy+gt*ty),mask)
            tl.atomic_add(DA+a+15+b,gd*step+gs*y,mask,sem="relaxed")
        else:
            arrival += q*step
            transition += q*y
    if BACK:
        tl.atomic_add(DP+src,tl.where(raw>=eps,ds,0.),mask,sem="relaxed")
        if not ROOT:
            tl.atomic_add(DP+src-2,gd,mask,sem="relaxed")
    else:
        if not ROOT:
            arrival += tl.load(P+src-2,mask,0.)
        tl.store(Out+4*j+rf,arrival,mask)
        tl.store(Out+4*j+2+rf,transition,mask)


def pack(flow):
    f = flow.f
    # [wire delay, pre/post delay, output load, insertion probabilities]
    fields = (flow.direct,flow.up.flatten(1),flow.down.flatten(1),
              flow.out_load.flatten(1),flow.q)
    return torch.cat(fields,1).index_select(0,f.stage_order).split(f.stage_lengths)


def _run(slew, data, out, tables, blocks, grads=None):
    x,y,z = tables
    ranges = []
    start = 0
    for _,parent in blocks:
        ranges.append((start,parent))
        start += len(parent)
    back = grads is not None
    for i in (reversed(range(len(blocks))) if back else range(len(blocks))):
        start,parent = ranges[i]
        prev = ranges[i-1][0] if i else 0
        p = out[prev:] if i else slew
        if back:
            gs,ga,go = grads
            g,da,dp = go[start:],ga[start:],go[prev:] if i else gs
        else:
            g = da = dp = out
        _edge[(triton.cdiv(2*len(parent),128),)](
            p,data[start:],parent,out[start:],x,y,z,g,da,dp,len(parent),
            NX=x.shape[1],NY=y.shape[1],ROOT=i==0,BACK=back,BLOCK=128)


class Stage(torch.autograd.Function):
    @staticmethod
    def forward(ctx, slew, data, tables, blocks):
        out = data.new_empty((len(data),4))
        _run(slew,data,out,tables,blocks)
        ctx.save_for_backward(slew,data,out)
        ctx.tables,ctx.blocks = tables,blocks
        return out

    @staticmethod
    def backward(ctx, grad):
        slew,data,out = ctx.saved_tensors
        gs,ga = torch.zeros_like(slew),torch.zeros_like(data)
        go = grad.clone(memory_format=torch.contiguous_format)
        _run(slew,data,out,ctx.tables,ctx.blocks,(gs,ga,go))
        return gs,ga,None,None


@triton.jit(do_not_specialize=["n"])
def _cell_lookup(Rows, X, Y, Z, Slew, Load, Out, Grad, DS, DL, n,
                 NX: tl.constexpr, NY: tl.constexpr, BACK: tl.constexpr, BLOCK: tl.constexpr):
    k = tl.program_id(0)*BLOCK + tl.arange(0, BLOCK)
    mask = k < n
    # Masked lanes read the valid first table, never an out-of-bounds grid.
    row = tl.load(Rows+k, mask, 0)
    s = tl.load(Slew+k, mask, 0.)
    c = tl.load(Load+k, mask, 0.)
    value, dx, dy = _lookup(X, Y, Z, row, s, c, NX, NY)
    if BACK:
        g = tl.load(Grad+k, mask, 0.)
        tl.store(DS+k, dx*g, mask)
        tl.store(DL+k, dy*g, mask)
    else:
        tl.store(Out+k, value, mask)


class CellLookup(torch.autograd.Function):
    """Bilinear interpolation on immutable tables, recomputing local partials."""
    @staticmethod
    def forward(ctx, rows, slew, load, lut):
        rows, slew, load = rows.contiguous(), slew.contiguous(), load.contiguous()
        value = torch.empty_like(slew)
        ctx.save_for_backward(rows, slew, load, lut.x, lut.y, lut.z)
        _cell_lookup[(triton.cdiv(rows.numel(), 128),)](
            rows, lut.x, lut.y, lut.z, slew, load, value, value, value, value, rows.numel(),
            NX=lut.x.shape[1], NY=lut.y.shape[1], BACK=False, BLOCK=128)
        return value

    @staticmethod
    def backward(ctx, grad):
        rows, slew, load, x, y, z = ctx.saved_tensors
        ds, dl = torch.empty_like(slew), torch.empty_like(load)
        _cell_lookup[(triton.cdiv(rows.numel(), 128),)](
            rows, x, y, z, slew, load, ds, grad.contiguous(), ds, dl, rows.numel(),
            NX=x.shape[1], NY=y.shape[1], BACK=True, BLOCK=128)
        return None, ds, dl, None
