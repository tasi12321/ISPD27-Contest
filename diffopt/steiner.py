"""Differentiable Hanan-grid branching and AES signal-net materialization."""
from collections import defaultdict
from importlib.util import find_spec
import re

import torch

from . import hold, position
from .circuit import ROOT
from .network import canonical, ids
from .propagate import wire_slew as rc_slew


def wire_slew(slew, delay):
    # Coincident Hanan nodes and ideal input ports can both be zero.
    return rc_slew(slew.clamp_min(1e-9), delay)


def branches(root, sinks, points):
    """Partition at a spatial median, attach groups at their nearest Hanan point.

    A point is a pair of terminal indices, one supplying each coordinate.
    Keep distinct coincident terminals but contract zero-length junctions.
    """
    out = []
    def visit(parent, anchor, group, depth):
        if len(group) == 1:
            j = group[0]
            out.append((parent, anchor, (j, j), j, depth))
            return
        axes = [sorted(group, key=lambda j: points[j][k]) for k in range(2)]
        spread = []
        child = []
        for k, order in enumerate(axes):
            lo, hi = order[0], order[-1]
            x = points[anchor[k]][k]
            spread.append(points[hi][k]-points[lo][k])
            child.append(lo if x < points[lo][k] else hi if x > points[hi][k] else anchor[k])
        if tuple(child) != anchor:
            out.append((parent, anchor, tuple(child), None, depth))
            parent, anchor, depth = len(out)-1, tuple(child), depth+1
        order = axes[int(spread[1] > spread[0])]
        mid = len(order)//2
        visit(parent, anchor, order[:mid], depth)
        visit(parent, anchor, order[mid:], depth)
    visit(-1, (root, root), sinks, 0)
    return out


class Forest:
    def __init__(self, net, model, backend="auto"):
        device = net.original.device
        supported = (device.type == "cuda" and torch.version.cuda is not None
                     and torch.cuda.get_device_capability(device) >= (7, 0)
                     and find_spec("triton") is not None)
        if backend == "triton" and not supported:
            raise RuntimeError("Triton branches require Triton and NVIDIA CUDA capability >= 7.0")
        self.fast = supported and backend != "torch"
        def index(data):
            return ids(data).to(device)
        def vec(data):
            return net.original.new_tensor(data)
        cells = {i:(m,int(x),int(y),o) for i,m,x,y,_,_,o,_ in
                 map(str.split,(net.directory/"cells.tsv").read_text().splitlines())}
        pins = position.pin_centers()
        order = {name:j for j,name in enumerate(net.options)}
        text = (ROOT/"benchmarks"/net.design/"input.def").read_text()
        ports = {n:(int(x),int(y)) for n,x,y in re.findall(
            r"^ +- (\S+) \+ NET [^;]+?\+ PLACED \( (\d+) (\d+) \)",text,re.M)}
        points, owners = [], []
        def terminal(i, pin):
            if i is None:
                point = ports[pin]
                owner = len(order)
            else:
                m,x,y,o = cells[i]
                u,v = pins[m,pin]
                point = x+u, y+(270-v if o=="MX" else v)
                owner = order.get(i, len(order))
            points.append(point)
            owners.append(owner)
            return len(points)-1
        stage = {i:k for k,level in enumerate(net.levels,1) for i in level}
        sinks = defaultdict(list)
        self.pins = {}
        for i in net.options:
            for p,n in net.pins[i].items():
                if p not in net.outputs[i] and p != "CLK":
                    t = terminal(i,p)
                    sinks[n].append(t)
                    self.pins[t] = i,p
        # The public AES output ports each have a dedicated output driver.
        self.output_drivers = {}
        for n in model.rc.ports:
            if n in sinks:
                raise ValueError(f"Shared output port net {n}")
            t = terminal(None,n)
            sinks[n].append(t)
            self.pins[t] = ("PIN",n)
            self.output_drivers[n] = net.drivers[n]
        self.nodes = []
        groups = defaultdict(list)
        levels = [defaultdict(list) for _ in range(len(net.levels)+1)]
        starts, ends, drivers, leaf, sink, registers = [], [], [], [], [], []
        regs = set(net.regs)
        for n, terminals in sinks.items():
            i,p = net.drivers.get(n,(None,n))
            root = terminal(i,p)
            start = len(self.nodes)
            for parent,a,b,t,depth in branches(root,terminals,points):
                j = len(self.nodes)
                parent = parent+start if parent >= 0 else -1
                self.nodes.append((n,parent,t))
                groups[depth].append(j)
                levels[stage.get(i,0)][depth].append(j)
                starts.append(a)
                ends.append(b)
                drivers.append(net.net_id[n])
                if t is not None:
                    cell,pin = self.pins[t]
                    leaf.append(j)
                    sink.append(model.rc.sink[pin if cell=="PIN" else canonical(cell+"/"+pin)])
                    if cell in regs and pin == "D":
                        registers.append(j)
        self.num_nets = len(sinks)
        self.count = len(self.nodes)
        self.points, self.owner = vec(points), index(owners)
        self.a, self.b = index(starts), index(ends)
        self.axes = torch.arange(2,device=device)
        self.driver = index(drivers)
        self.leaf, self.sink, self.registers = index(leaf), index(sink), index(registers)
        self.layers = []
        for depth, nodes in sorted(groups.items(),reverse=True):
            parents = [self.nodes[j][1] for j in nodes] if depth else [drivers[j] for j in nodes]
            self.layers.append((index(nodes),index(parents)))
        self.stages = []
        for stage_groups in levels:
            prev, blocks, flat = {}, [], []
            for depth,nodes in sorted(stage_groups.items()):
                upstream = [prev[self.nodes[j][1]] if depth else drivers[j] for j in nodes]
                blocks.append((index(nodes),index(upstream)))
                prev = {j:k for k,j in enumerate(nodes)}
                flat.extend(nodes)
            self.stages.append((blocks,index(flat)))
        self.stage_order = torch.cat([flat for _,flat in self.stages])
        self.stage_lengths = [len(flat) for _,flat in self.stages]
        self.reference = (self.points[self.a,self.axes]-self.points[self.b,self.axes]).abs().sum(1)
        total = vec([0.]*len(net.nets)).index_add_(0,self.driver,self.reference)
        # Keep the 270 DBU floor as a fixed access length, including it in
        # both the reference fit and the actual path so no SPEF C disappears.
        edges = torch.bincount(self.driver,minlength=len(net.nets))
        self.access = ((270.-total).relu()/edges.clamp_min(1))[self.driver,None]
        self.reference += self.access[:,0]
        self.length = total.clamp_min(270.)
        self.root_ids = self.driver.unique()
        self.internal = self.count-len(leaf)
        print("Steiner nets, edges, junctions, depth:", self.num_nets,self.count,self.internal,len(self.layers))

    def geometry(self, xy, shifts):
        pts = self.points
        if shifts is not None:
            moves = position.xy_shift(shifts)
            pts = pts + torch.cat((moves,moves.new_zeros(1,2)))[self.owner]*54
        a,b = pts[self.a,self.axes], pts[self.b,self.axes]
        return a,b,position.center(a,b,xy)

    def prepare(self, model):
        rc = model.rc
        # Use SPEF C per net. Fit R per DBU to the sum of root-to-pin resistances.
        diag = rc.row == rc.col
        resistance = self.length.new_zeros(len(rc.sink))
        resistance.index_add_(0,rc.row[diag],rc.shared[diag,0])
        total = self.length.new_zeros(len(self.length)).index_add_(0,rc.drivers,resistance)
        path = torch.zeros_like(self.reference)
        for depth,(j,par) in enumerate(reversed(self.layers)):
            path[j] = self.reference[j] + (path[par] if depth else 0.)
        distance = torch.zeros_like(total).index_add_(0,self.driver[self.leaf],path[self.leaf])
        model.tree_c = (rc.wire_cap[:,0]/self.length)[self.driver,None]
        model.tree_r = (total/distance.clamp_min(270.))[self.driver,None]
        model.branch_rows = torch.cat((model.buffer_delay[:4],model.buffer_slew[:4]))
        model.forest = self
        if self.fast:
            lut = model.bank.lut
            model.branch_tables = tuple(t[model.branch_rows].contiguous() for t in (lut.x,lut.y,lut.z))


class Flow:
    """One STA pass. Accumulate branch loads bottom-up, then propagate by logic level."""
    def __init__(self, f, model, p, late, q, xy, shifts):
        self.f, self.model, self.q = f,model,q
        rc = model.rc
        pin = rc.pin_load(p,late)
        a,b,center = f.geometry(xy,shifts)
        offsets = model.buf_offsets
        direct = (a-b).abs().sum(1,keepdim=True)
        up = (center[:,None]+offsets[:,0]-a[:,None]).abs().sum(2)
        down = (center[:,None]+offsets[:,1]-b[:,None]).abs().sum(2)
        direct = direct + f.access
        up, down = up + .5*f.access, down + .5*f.access
        c,r = model.tree_c, model.tree_r
        cin = model.buffer_cap[:,:,int(late)]
        cu,cd = (up*c)[:,:,None], (down*c)[:,:,None]
        contribution = cin+cu
        bypass = direct*c
        local = p.new_zeros((f.count,2)).index_copy(0,f.leaf,pin[f.sink])
        base = rc.wire_cap.expand(-1,2).index_add(0,rc.drivers,pin)
        load = base.index_fill(0,f.root_ids,0.)
        for depth,(j,par) in enumerate(f.layers):
            term = q[j,:1]*(local[j]+bypass[j]) + (q[j,1:,None]*contribution[j]).sum(1)
            if depth == len(f.layers)-1:
                load = load.index_add(0,par,term)
            else:
                local = local.index_add(0,par,term)
        self.load = load
        self.out_load = local[:,None]+cd
        self.up = (up*r)[:,:,None]*(cin+cu*.5)
        self.down = (down*r)[:,:,None]*(local[:,None]+cd*.5)
        self.direct = direct*r*(local+bypass*.5)
        # Only passive wire delay enters the existing driver shielding correction.
        passive = q[:,:1]*self.direct+(q[:,1:,None]*self.up).sum(1)
        path = torch.zeros_like(local)
        for depth,(j,par) in enumerate(reversed(f.layers)):
            path = path.index_copy(0,j,passive[j]+(path[par]*q[j,:1] if depth else 0.))
        wire = rc.wire_delay.expand(-1,2).index_add(0,rc.row,rc.shared*pin[rc.col])
        self.wire = wire.index_copy(0,f.sink,path[f.leaf])
        self.delays = torch.zeros_like(local)
        self.slews = torch.zeros_like(local)
        self.sink_delay = self.wire
        self.sink_slew = torch.zeros_like(self.wire)

        if f.fast:
            from .branch_cuda import pack
            self.packed = pack(self)

    def fused(self,stage,slew,blocks):
        from .branch_cuda import Stage
        out = Stage.apply(slew.contiguous(),self.packed[stage],self.model.branch_tables,blocks)
        return out[:,:2],out[:,2:]

    def propagate(self, stage, slew):
        f = self.f
        blocks,flat = f.stages[stage]
        if not blocks:
            return
        if f.fast:
            delay,transition = self.fused(stage,slew,blocks)
        else:
            delay,transition = self.reference(slew,blocks)
        self.delays = self.delays.index_copy(0,flat,delay)
        self.slews = self.slews.index_copy(0,flat,transition)
        self.sink_delay = self.wire.index_copy(0,f.sink,self.delays[f.leaf])
        self.sink_slew = self.sink_slew.index_copy(0,f.sink,self.slews[f.leaf])

    def reference(self,slew,blocks):
        m = self.model
        delays, slews = [], []
        for depth,(j,par) in enumerate(blocks):
            s = slews[-1][par] if depth else slew[par]
            x = wire_slew(s[:,None],self.up[j]).flatten()
            y = self.out_load[j].flatten()
            # Query both delay and slew tables in one batched interpolation.
            rows = m.branch_rows[:,None].expand(-1,len(j)).T.flatten()
            xx = x.view(-1,4).repeat(1,2).flatten()
            yy = y.view(-1,4).repeat(1,2).flatten()
            delay,transition = m.bank.lookup(rows,xx,yy).view(-1,2,2,2).unbind(1)
            q = self.q[j]
            def mix(direct, buffered):
                return q[:,:1]*direct+(q[:,1:,None]*buffered).sum(1)
            step = mix(self.direct[j],self.up[j]+delay+self.down[j])
            delays.append(step+(delays[-1][par] if depth else 0.))
            slews.append(mix(wire_slew(s,self.direct[j]),
                             wire_slew(transition,self.down[j])))
        return torch.cat(delays),torch.cat(slews)


def connections(f, placed):
    """Each sink and inserted A pin sees its nearest inserted ancestor."""
    current = []
    inputs, edits = {}, {}
    for j,(n,parent,terminal) in enumerate(f.nodes):
        upstream = n if parent < 0 else current[parent]
        if j in placed:
            inputs[j] = upstream
            upstream = f"diff_branch_{j}"
        current.append(upstream)
        if terminal is not None and n != upstream:
            edits[f.pins[terminal]] = n,upstream
    return inputs, edits


def verilog_name(n):
    if "\\" in n:
        return "\\"+n.replace("\\","")+" "
    return n


def insert(f, net, output, selected, masters, centers, moves):
    placements = list(hold.sites(net.directory,selected,masters,masters,centers,moves))
    if not placements:
        return []
    name = getattr(net, "design", "aes")
    design,verilog = output/f"{name}.def",output/f"{name}.v"
    d,v = design.read_text(),verilog.read_text()
    inputs,edits = connections(f,{j for j,*_ in placements})
    destinations = defaultdict(list)
    cells, wires, buffers = [], [], []
    for j,x,y,orient in placements:
        inst, wire, master = f"diff_buf_{j}", f"diff_branch_{j}", masters[j]
        cells.append(f"    - {inst} {master} + PLACED ( {x} {y} ) {orient} ;")
        source,output_net = inputs[j],wire
        if source in f.output_drivers:
            # Keep the port on its original net. Split off the old driver.
            del edits["PIN",source]
            edits[f.output_drivers[source]] = source,wire
            source,output_net = wire,source
        destinations[source].append(f"( {inst} A )")
        if output_net != wire:
            destinations[output_net].append(f"( {inst} Y )")
        wires.append(f" wire {wire};")
        buffers.append(f" {master} {inst} (.A({verilog_name(source)}), .Y({output_net}));")
    by_inst = defaultdict(dict)
    for (inst,pin),(old,new) in edits.items():
        token = f"( {inst} {pin} )"
        destinations[new].append(token)
        by_inst[inst.replace("\\","")][pin] = old,new
    # Preserve DEF net names, including escaped bus syntax.
    seen = set()
    def rewrite_net(m):
        n, body = m[1], m[2]
        if n not in destinations:
            return m[0]
        def remove(pin):
            key = pin[1],pin[2]
            if key in edits and edits[key][0] == n:
                seen.add(key)
                return ""
            return pin[0]
        kept = re.sub(r"\( (\S+) (\S+) \)",remove,body)
        return f"    - {n} {kept.strip()} " + " ".join(destinations[n]) + " + USE SIGNAL ;"
    d = re.sub(r"^    - (\S+) (\( [^;]*?)\+ USE SIGNAL ;",rewrite_net,d,flags=re.M)
    if seen != edits.keys():
        raise ValueError(f"Missed {len(edits)-len(seen)} DEF sink edits")
    nets = []
    for j in inputs:
        wire = f"diff_branch_{j}"
        if not destinations[wire]:
            raise ValueError("Empty inserted branch")
        driver = "" if inputs[j] in f.output_drivers else f"( diff_buf_{j} Y ) "
        nets.append(f"    - {wire} {driver}" + " ".join(destinations[wire]) + " + USE SIGNAL ;")
    for rail in ("VDD","VSS"):
        token = f"( PIN {rail} )"
        d = d.replace(token,token+" "+" ".join(f"( diff_buf_{j} {rail} )" for j in inputs),1)
    for section,lines in (("COMPONENTS",cells),("NETS",nets)):
        d,count = re.subn(rf"^{section} (\d+) ;",lambda m:f"{section} {int(m[1])+len(lines)} ;",d,flags=re.M)
        if count != 1:
            raise ValueError(section)
        d = d.replace("END "+section,"\n".join(lines)+"\nEND "+section)
    def rewrite_cell(m):
        name = m[1].lstrip("\\")
        text = m[0]
        for pin,(old,new) in by_inst.pop(name,{}).items():
            token = f".{pin}({verilog_name(old)})"
            if text.count(token) != 1:
                raise ValueError(f"Missing {name} {token}")
            text = text.replace(token,f".{pin}({new})")
        return text
    v = re.sub(r"^ +\w+ +(\S+) +\([^;]+;",rewrite_cell,v,flags=re.M)
    if by_inst:
        raise ValueError(f"Unmatched instance {next(iter(by_inst))}")
    v = v.replace(" wire ","\n".join(wires)+"\n wire ",1)
    v = v.replace("endmodule","\n".join(buffers)+"\nendmodule")
    design.write_text(d)
    verilog.write_text(v)
    return placements
