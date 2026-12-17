"""AES cell movement, hybrid density and order-preserving row legalization."""
from collections import defaultdict
import re

import torch

from . import position
from .hold import BUFFERS
from .network import ids, canonical

SITE = 54


def pack(targets, widths, left, right):
    """Bounded isotonic regression of left edges after removing packed widths."""
    slack = right-left-sum(widths)
    if slack < 0:
        raise ValueError("Infeasible row segment")
    blocks, starts = [], []
    start = left
    for x, w in zip(targets, widths):
        starts.append(start)
        blocks.append((x-start, 1))
        while len(blocks) > 1:
            a, n = blocks[-2]
            b, m = blocks[-1]
            if a*m <= b*n:
                break
            blocks[-2:] = [(a+b, n+m)]
        start += w
    offsets = [min(slack, max(0, round(a/n))) for a, n in blocks for _ in range(n)]
    return [x+y for x, y in zip(starts, offsets)]


class Rows:
    def __init__(self, net):
        d = net.directory
        self.width = {m: int(w)//SITE for m,w,_ in map(str.split,(d/"masters.tsv").read_text().splitlines())}
        self.cell = {}
        rows = defaultdict(list)
        for i,m,x,y,end,top,orient,fixed in map(str.split,(d/"cells.tsv").read_text().splitlines()):
            if int(x)%SITE or int(end)-int(x) != SITE*self.width[m] or int(top)-int(y) != 270:
                raise ValueError(f"Unexpected row geometry at {i}")
            self.cell[i] = (int(x)//SITE, int(y), m)
            rows[int(y)].append(i)
        self.bounds = list(map(int,(d/"core.tsv").read_text().split()))
        self.segments = []
        self.spans = []
        self.limit = {}
        self.choices = net.choices
        for y, row in rows.items():
            left, run = self.bounds[0]//SITE, []
            for i in sorted(row, key=self.cell.get) + [None]:
                x = self.cell[i][0] if i else self.bounds[2]//SITE
                if run:
                    self.limit[run[-1]] = x-self.cell[run[-1]][0]
                if i in net.choices:
                    run.append(i)
                else:
                    if x > left:
                        self.spans.append((y, left, x, run))
                    if run:
                        self.segments.append((left,x,run))
                    if i:
                        left = x+self.width[self.cell[i][2]]
                    run = []

    def redistribute(self, selected, shifts):
        """Try adjacent segments before shrinking cells. Costs are in site units."""
        by_y = defaultdict(list)
        segments = []
        for y, left, right, names in self.spans:
            by_y[y].append(len(segments))
            segments.append((y, left, right, list(names)))
        crossed = {}

        def target(i):
            return self.cell[i][0] + shifts[i][0]

        def cost(k, cells):
            y, left, right, _ = segments[k]
            widths = [self.width[selected[i]] for i in cells]
            excess = sum(widths) - (right-left)
            if excess > 0:
                return 1000 + 50*excess
            xs = pack([target(i) for i in cells], widths, left, right)
            total = 0.
            for i, x in zip(cells, xs):
                ox, oy, _ = self.cell[i]
                dy = (y-oy)/SITE
                total += abs(x-ox) + abs(dy)
                total += .5*abs(x-target(i)) + 1.5*abs(dy-shifts[i][1])
            return total

        scores = [cost(k, s[3]) for k,s in enumerate(segments)]
        for k in sorted(range(len(segments)), key=lambda k: -scores[k]):
            y, left, right, cells = segments[k]
            # A transfer must improve the sum of both packed segment costs.
            for i in sorted(cells, key=lambda i: -abs(shifts[i][1])):
                if i in crossed or (scores[k] < 5 and abs(shifts[i][1]) < 2.5):
                    continue
                rest = cells.copy()
                rest.remove(i)
                local = cost(k, rest)
                if scores[k] - local < 2:
                    continue
                best, gain = None, 0.
                for ny in (y-270, y+270):
                    for j in by_y[ny]:
                        _, lo, hi, neighbors = segments[j]
                        if not lo-4 <= target(i) < hi+4:
                            continue
                        trial = sorted(neighbors+[i], key=lambda a: self.cell[a][0])
                        if sum(self.width[selected[a]] for a in trial) > hi-lo:
                            continue
                        remote = cost(j, trial)
                        improvement = scores[k] + scores[j] - local - remote
                        if improvement > gain:
                            best, gain = (j, trial, remote, ny), improvement
                if best:
                    j, trial, remote, ny = best
                    cells[:] = rest
                    segments[j][3][:] = trial
                    scores[k], scores[j] = local, remote
                    crossed[i] = (ny, "FS" if (ny-self.bounds[1])//270 % 2 else "N")
        return [(l,r,n) for _,l,r,n in segments if n], crossed

    def legalize(self, selected, shifts, protected=(), cross=False):
        """Trim expansions only as needed, preserving slew repairs where possible."""
        w = self.width
        moves, reverted = {}, []
        requested = sum(w[m] > self.limit[i] for i,m in selected.items())
        segments, crossed = self.segments, {}
        if cross:
            segments, crossed = self.redistribute(selected, shifts)
            shifts = {i: v[0] for i,v in shifts.items()}
        for left,right,run in segments:
            excess = sum(w[selected[i]] for i in run)-(right-left)
            if excess > 0:
                def priority(i):
                    return (i in protected, w[self.cell[i][2]] - w[selected[i]])
                for i in sorted(run, key=priority):
                    old, chosen = self.cell[i][2], selected[i]
                    if w[chosen] <= w[old]:
                        continue
                    limit = max(w[old], w[chosen]-excess)
                    vt = chosen.rsplit("_", 1)[-1]
                    options = [m for m in self.choices[i] if w[old] <= w[m] <= limit
                               and m.rsplit("_", 1)[-1] == vt]
                    replacement = max(options, key=w.get, default=old)
                    excess -= w[chosen]-w[replacement]
                    selected[i] = replacement
                    reverted.append(i)
                    if excess <= 0:
                        break
            targets = [self.cell[i][0]+shifts[i] for i in run]
            placed = pack(targets, [w[selected[i]] for i in run], left, right)
            for i,x in zip(run,placed):
                if i in crossed:
                    moves[i] = (x*SITE, *crossed[i])
                elif x != self.cell[i][0]:
                    moves[i] = x*SITE
        retained = sum(w[m] > self.limit[i] for i,m in selected.items())
        return moves, dict(requested_extra=requested, retained_extra=retained,
                           reverted=len(reverted), moved=len(moves), crossed=len(crossed))


def write_moves(path, moves):
    seen = set()
    def update(m):
        if m[1] not in moves:
            return m[0]
        seen.add(m[1])
        move = moves[m[1]]
        x, y, orient = move if isinstance(move, tuple) else (move, m[3], m[4])
        return m[0][:m.start(2)-m.start()] + f"{x} {y} ) {orient}"
    data = re.sub(r"^ +- (\S+) \S+ (?:\+ SOURCE \w+ )?\+ PLACED \( (\d+) (\d+) \) (\w+)", update, path.read_text(), flags=re.M)
    if seen != moves.keys():
        raise ValueError(f"Missing DEF moves {moves.keys()-seen}")
    path.write_text(data)


def deposit(xy, area, size, bins=32):
    """Normalized quadratic B-spline over the nine closest bin centers."""
    pos = xy/size-.5
    base = pos.detach().round()
    delta = pos-base
    weights = torch.stack((.5*(.5-delta)**2, .75-delta**2, .5*(.5+delta)**2), 2)
    axis = (base.long()[:,:,None]+torch.arange(-1,2,device=xy.device)).clamp(0,bins-1)
    index = axis[:,0,:,None]*bins+axis[:,1,None,:]
    values = weights[:,0,:,None]*weights[:,1,None,:]*area[:,None,None]
    return area.new_zeros(bins*bins).index_add_(0,index.flatten(),values.flatten()).view(bins,bins)/size.prod()


class Placement:
    def __init__(self, net, model, cross=False):
        self.rows = rows = Rows(net)
        self.net = net
        self.order = order = {i:j for j,i in enumerate(net.options)}
        device = net.original.device
        def vec(data):
            return net.original.new_tensor(data)
        self.xy = vec([[rows.cell[i][0]*SITE,rows.cell[i][1]+135] for i in order])
        self.width = vec([rows.width[m] for opts in net.options.values() for m in opts])
        self.active = vec([i in net.choices for i in order])
        shape = (len(order), 2) if cross else (len(order),)
        self.raw = net.original.new_zeros(shape, requires_grad=True)
        self.radius = vec([4., 5.])
        self.buffer_width = vec([rows.width[m] for m in BUFFERS])
        self.origin = vec(rows.bounds[:2])
        self.size = (vec(rows.bounds[2:])-self.origin)/32
        self.fixed = vec([[x*SITE+rows.width[m]*SITE/2,y+135,rows.width[m]*SITE*270]
                          for i,(x,y,m) in rows.cell.items() if i not in order])
        self.fixed_rho = deposit(self.fixed[:,:2]-self.origin,self.fixed[:,2],self.size)
        pairs = [(order[a],order[b]) for _,_,run in rows.segments for a,b in zip(run,run[1:])]
        self.l, self.r = ids([a for a,b in pairs]).to(device), ids([b for a,b in pairs]).to(device)
        k = torch.fft.fftfreq(64,device=device,dtype=net.original.dtype)*6.283185307
        k2 = k[:,None]**2+k[None,:]**2
        self.kernel = torch.where(k2==0,0.,1/k2)
        self.model = model

    def shift(self):
        if self.raw.ndim == 2:
            return self.active[:,None]*self.radius*torch.tanh(self.raw/self.radius)
        return self.active*4*torch.tanh(self.raw/4)

    def loss(self,p,q,xy):
        w = p.new_zeros(len(self.order)).index_add_(0,self.net.group,p*self.width)
        shift = self.shift()
        delta = position.xy_shift(shift)
        x = self.xy[:,0]/SITE+delta[:,0]
        y = self.xy[:,1]+delta[:,1]*SITE
        bw = q[:,1:]@self.buffer_width
        src = self.model.src_xy + delta[self.model.reg_src]*SITE
        centers = (self.model.forest.geometry(xy,shift)[2] if hasattr(self.model,"forest")
                   else position.center(src,self.model.dst_xy,xy))
        points = torch.cat((torch.stack(((x+w.detach()/2)*SITE,y),1),centers))-self.origin
        area = torch.cat((w,bw))*SITE*270
        # Eq. 23-25: overflow only for widths, electrostatic energy only for positions.
        rho = deposit(points.detach(),area,self.size)+self.fixed_rho
        bell = (rho-.75).relu().square().mean()
        charge = deposit(points,area.detach(),self.size)+self.fixed_rho
        even = torch.cat((charge,charge.flip(0)),0)
        even = torch.cat((even,even.flip(1)),1)
        spectrum = torch.fft.fft2(even, norm="ortho")
        energy = (spectrum.abs().square()*self.kernel).mean()
        overlap = (x[self.l]+w[self.l]-x[self.r]).relu()
        if shift.ndim == 2:
            overlap = overlap * (1 - (y[self.l]-y[self.r]).abs()/270).relu()
        return (bell*.6 + energy*.003 + .015*overlap.square().mean()
                + .18*(torch.hypot(delta,delta.new_tensor(.15))-.15).sum(1).mean())


def prepare(model, order, rows):
    """Compile data pin pairs for a first-order point-to-point RC update."""
    net = model.net
    model.reg_src = ids([order[net.drivers[net.pins[i]["D"]][0]] for i in net.regs]).to(net.original.device)
    pairs = []
    for i in net.logic:
        for pin,n in net.pins[i].items():
            if pin in net.outputs[i] or n not in net.drivers:
                continue
            a = net.drivers[n][0]
            if a not in order:
                continue
            j = model.rc.sink[canonical(i+"/"+pin)]
            x,y,m = rows.cell[a]
            u,v,t = rows.cell[i]
            pairs.append((j,order[a],order[i],(x-u+(rows.width[m]-rows.width[t])/2)*SITE,y-v))
    j,a,b,dx,dy = zip(*pairs)
    j = ids(j).to(net.original.device)
    keep = model.fanout[model.rc.drivers[j]]==1
    model.move_pins = j[keep]
    model.move_ids = model.rc.drivers[model.move_pins]
    model.move_src, model.move_dst = [ids(data).to(j.device)[keep] for data in (a,b)]
    model.dx, model.dy = [net.original.new_tensor(data)[keep] for data in (dx,dy)]


def adjust(model, shift, load, wire):
    pins, nets = model.move_pins, model.move_ids
    delta = (shift[model.move_src]-shift[model.move_dst])*SITE
    dx, dy = position.xy_shift(delta).unbind(1)
    length = model.dx.abs()+model.dy.abs()
    scale = 1 + ((model.dx+dx).abs()+(model.dy+dy).abs()-length)/(length+540.)
    scale = scale[:,None]
    new_load = load[nets]+(scale-1)*model.rc.wire_cap[nets]
    new_wire = scale*(wire[pins]+(scale-1)*model.rc.wire_delay[pins])
    return load.index_copy(0,nets,new_load), wire.index_copy(0,pins,new_wire)
