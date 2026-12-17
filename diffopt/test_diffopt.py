"""Run with python3 -m unittest diffopt.test_diffopt after extract.sh."""
import csv
import os
from pathlib import Path
import tempfile
import unittest

import torch
from .circuit import ROOT, Tree, write_design
from .liberty import LUT
from .optimize import Objective, optimize
from .timing import CORNERS, Model, tensor
from .validate import compare


class Primitives(unittest.TestCase):
    def test_lut_interpolate_and_extrapolate(self):
        lut = LUT([([0, 1], [1, 3], [3, 9, 5, 11])] * 2)
        x = tensor([0.5, 1.5]).requires_grad_()
        y = tensor([2., 0.5]).requires_grad_()
        torch.testing.assert_close(lut(x, y), tensor([7, 4.5]))
        self.assertTrue(torch.autograd.gradcheck(lut, (x, y)))

    def test_elmore_shared_branch(self):
        tree = Tree("""*CONN
*I driver:Y O
*I a:A I
*I b:B I
*CAP
1 fork 0.5
*RES
1 driver:Y fork 1
2 fork a:A 2
3 fork b:B 3""")
        cap = tensor(1.).requires_grad_()
        load, delay = tree.elmore({"a:A": cap, "b:B": 2.})
        self.assertEqual(float(load.detach()), 3.5)
        self.assertEqual(float(delay["a:A"].detach()), 5.5)
        self.assertEqual(float(delay["b:B"].detach()), 9.5)
        delay["b:B"].backward()
        self.assertEqual(float(cap.grad), 1.)


class Halfadder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        export = Path(os.environ.get("DIFF_EXPORT", ROOT / "runs/diffopt/ha"))
        if not export.is_dir():
            raise unittest.SkipTest("Run bash diffopt/extract.sh halfadder runs/diffopt/ha first")
        cls.model = Model(export)

    def test_opensta_reference(self):
        with (ROOT / "evaluator/reference_results/halfadder/baseline.csv").open() as f:
            ref = {r["corner"]: r for r in csv.DictReader(f)}
        gold = tensor([[[float(ref[c][f"{kind}_{metric}_ns"])*1000
                         for metric in ("wns", "tns")] for kind in ("setup", "hold")]
                       for c in CORNERS])
        torch.testing.assert_close(self.model.metrics(self.model.original), gold, atol=0.3, rtol=0)

    def test_logit_gradients(self):
        objective = Objective(self.model)
        logits = (self.model.original * 5.).requires_grad_()
        self.assertTrue(torch.autograd.gradcheck(
            lambda u: objective(u.softmax(-1), tau=0.25), (logits,)))

    def test_discrete_solution(self):
        m = self.model
        self.assertEqual(m.shape, (2, 6))
        ids, _, _ = optimize(m)
        selection = {inst: opts[i] for (inst, opts), i in zip(m.options.items(), ids)}
        check = compare(m, selection)
        self.assertEqual(check["combinations"], 36)
        self.assertEqual(check["actual_rank"], 1)
        self.assertGreater(check["spearman"], 0.95)
        self.assertLess(check["wns_max_error_ps"]["setup"], 0.5)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_design(ROOT / "benchmarks/halfadder", out, m.options, selection)
            for ext in ("def", "v"):
                filename = f"halfadder.{ext}"
                self.assertEqual((out / filename).read_bytes(),
                                 (ROOT / "tools/halfadder/best" / filename).read_bytes())


class Graph(unittest.TestCase):
    def test_aes_export(self):
        from .graph import levelize
        directory = Path(os.environ.get("DIFF_AES_EXPORT", ROOT / "runs/diffopt/aes"))
        if not directory.is_dir():
            self.skipTest("Run bash diffopt/extract.sh aes runs/diffopt/aes first")
        levels, summary = levelize(directory)
        self.assertEqual(summary["instances"], 15990)
        self.assertEqual(summary["nets"], 15846)
        self.assertEqual(summary["logic"], 14707)
        self.assertEqual(summary["registers"], 562)
        self.assertEqual(len(levels), 20)
        self.assertEqual(len({inst for level in levels for inst in level}), summary["logic"])


class Multilevel(unittest.TestCase):
    def test_segmented_extrema(self):
        from .propagate import segmented
        groups = torch.tensor([0, 1, 1, 0])
        data = tensor([[1, 3], [2, 8], [4, 5], [0, 7]]).requires_grad_()
        for late, expected in ((True, [[1, 7], [4, 8]]), (False, [[0, 3], [2, 5]])):
            torch.testing.assert_close(segmented(data, groups, 2, late), tensor(expected))
            self.assertTrue(torch.autograd.gradcheck(
                lambda x: segmented(x, groups, 2, late, tau=.5), (data,)))

    def test_aes_compact_sta(self):
        from .aes import AES
        from .aes_validate import compare as compare_aes, gradient_check
        from .network import Network
        d = Path(os.environ.get("DIFF_AES_EXPORT", ROOT/"runs/diffopt/aes"))
        if not (d/"TC_clocks.tsv").exists():
            self.skipTest("AES export unavailable")
        torch.set_num_threads(3)
        net = Network(d)
        model = AES(net, "TC", sta_mode="compact")
        self.assertFalse(hasattr(model.clock, "correction"))
        model.calibrate_endpoints()
        for mode in ("max", "min"):
            result = model.evaluate(net.original, mode)
            self.assertEqual(model._start(result.load, mode)[0].shape[1], 1)
            report = compare_aes(model, mode)
            self.assertEqual(report["endpoints"], 691)
            self.assertLess(report["maximum_ps"], 1e-8)
            self.assertGreater(gradient_check(model, mode)["nonzero_logits"], 0)

        model.to("cpu", torch.float32)
        self.assertEqual(net.group.dtype, torch.long)
        self.assertEqual(model.bank.lut.x.dtype, torch.float32)
        model.calibrate_endpoints()
        fp32 = model.evaluate(net.original, "max")
        model.calibrate_slew(fp32)
        self.assertEqual(fp32.slack.dtype, torch.float32)
        self.assertEqual(model.slew_offset.dtype, torch.float32)
        self.assertTrue(torch.isfinite(fp32.slack).all())

    def test_aes_timing(self):
        from .aes import AES
        from .aes_validate import compare as compare_aes, gradient_check
        from .network import Network
        directory = Path(os.environ.get("DIFF_AES_EXPORT", ROOT / "runs/diffopt/aes"))
        if not (directory / "TC_clocks.tsv").exists():
            self.skipTest("Run diffopt/extract.sh aes to generate clock and pin reports")
        torch.set_num_threads(3)
        net = Network(directory)
        prob = net.probabilities(net.original * 7)
        total = torch.zeros(len(net.options), dtype=prob.dtype).index_add_(0, net.group, prob)
        torch.testing.assert_close(total, torch.ones_like(total))
        model = AES(net, "TC")
        from . import position
        position.prepare(model)
        self.assertEqual(model.clock.sta_mode, "crpr")
        self.assertEqual(len(model.movable), 528)
        for mode in ("max", "min"):
            bypass = net.original.new_zeros((model.regs, 3))
            bypass[:, 0] = 1.
            initial = model.evaluate(net.original, mode)
            direct = model.evaluate(net.original, mode, buffers=bypass)
            for field in ("slack", "load", "wire", "slew"):
                torch.testing.assert_close(getattr(initial, field), getattr(direct, field))
            xy = bypass.new_full((model.regs, 2), .13, requires_grad=True)
            unchanged = model.evaluate(net.original, mode, buffers=bypass, positions=xy)
            for field in ("slack", "load", "wire", "slew"):
                torch.testing.assert_close(getattr(initial, field), getattr(unchanged, field))
            q = bypass.softmax(1)
            def position_loss(v):
                return model.evaluate(prob, mode, tau=.2, buffers=q, positions=v).slack.sum()
            grad_xy = torch.autograd.grad(position_loss(xy), xy)[0]
            self.assertTrue(torch.isfinite(grad_xy).all())
            self.assertGreater(grad_xy.abs().max().item(), 1e-4)
            delta_xy = torch.zeros_like(xy)
            delta_xy.flatten()[grad_xy.abs().argmax()] = 1e-4
            with torch.no_grad():
                estimate = (position_loss(xy+delta_xy) - position_loss(xy-delta_xy))/2e-4
            torch.testing.assert_close(estimate, (grad_xy*delta_xy).sum()/1e-4, rtol=2e-4, atol=1e-5)
            logits = bypass.clone().requires_grad_()
            def buffer_loss(u):
                return model.evaluate(prob, mode, tau=.2, buffers=u.softmax(1)).slack.sum()
            grad = torch.autograd.grad(buffer_loss(logits), logits)[0]
            self.assertTrue(torch.isfinite(grad).all())
            self.assertGreater(grad.abs().max().item(), 1e-4)
            direction = torch.zeros_like(logits)
            direction.flatten()[grad.abs().argmax()] = 1.
            with torch.no_grad():
                delta = direction * 1e-4
                fd = (buffer_loss(logits+delta) - buffer_loss(logits-delta)) / 2e-4
            torch.testing.assert_close(fd, (grad*direction).sum(), rtol=2e-4, atol=1e-5)
            result = compare_aes(model, mode)
            self.assertEqual(result["endpoints"], 691)
            self.assertEqual(len(result["levels"]), 21)
            self.assertLess(result["mae_ps"], 5.)
            wns, tns = result["predicted_ps"]
            ref_wns, ref_tns = result["opensta_ps"]
            self.assertLess(abs(wns-ref_wns), 10.)
            self.assertLess(abs(tns/ref_tns-1), 0.1)
            self.assertGreater(gradient_check(model, mode)["nonzero_logits"], 0)


class AdamSizing(unittest.TestCase):
    def test_projection_and_normalized_penalty(self):
        from types import SimpleNamespace
        from .aes_adam import project, penalty
        net = SimpleNamespace(group=torch.tensor([0, 1, 1, 2, 2, 2]),
                              options=["fixed", "a", "b"], choices=["a", "b"])
        counts = tensor([1, 2, 3])
        discrete = project(net, tensor([-4, -2, -3, 0, 1, 1]))
        torch.testing.assert_close(discrete, tensor([1, 1, 0, 0, 1, 0]))
        self.assertEqual(float(penalty(net, discrete, counts)), 0)
        uniform = 1 / counts[net.group]
        self.assertAlmostEqual(float(penalty(net, uniform, counts)), 1.)

    def test_accumulated_gradient(self):
        from types import SimpleNamespace
        from .aes_adam import Objective as Joint, penalty
        from .network import Network
        net = SimpleNamespace(original=tensor([1, 0, 1, 0, 0]),
                              group=torch.tensor([0, 0, 1, 1, 1]),
                              options=["a", "b"], choices=["a", "b"])
        net.probabilities = lambda u: Network.probabilities(net, u)
        def evaluate(p, mode, tau=0., buffers=None):
            metrics = -tensor([15., 1200.]) * (1+p[0]*p[-1]+p[2])
            if buffers is not None:
                metrics = metrics * (1 + p[1]*buffers[0, 1] + buffers[1, 2])
            return SimpleNamespace(metrics=lambda: metrics, slack=metrics[:1])
        models = [SimpleNamespace(corner=c, evaluate=evaluate,
                                  calibrate_slew=lambda r: None,
                                  violations=lambda p, r: p[:2] * 10, leakage=tensor([1,2,3,4,5]))
                  for c in CORNERS]
        obj = Joint(net, models)
        counts = tensor([2, 3])
        u = net.original.clone().requires_grad_()
        obj.backward(u, .5, counts)
        p = net.probabilities(u)
        full = obj.leakage @ p + .25*.5**2 * penalty(net, p, counts)
        for model in models:
            for mode in ("max", "min"):
                full = full + obj.loss(model, mode, evaluate(p, mode), p)
        torch.testing.assert_close(u.grad, torch.autograd.grad(full, u)[0])

        u.grad = None
        b = tensor([[2, 1, 0], [3, 0, 1]]).requires_grad_()
        obj.backward(u, .5, counts, b)
        p, q = net.probabilities(u), b.softmax(1)
        full = obj.leakage @ p + .25*.5**2 * penalty(net, p, counts)
        full += q[:, 1:].sum(0) @ obj.buffer_cost + .12*.5**2*(1-q.square().sum(1)).mean()
        for model in models:
            for mode in ("max", "min"):
                full += obj.loss(model, mode, evaluate(p, mode, buffers=q), p)
        torch.testing.assert_close((u.grad, b.grad), torch.autograd.grad(full, (u, b)))

    def test_mixed_buffer_widths(self):
        from .hold import sites, BUFFERS
        small, large = BUFFERS
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'masters.tsv').write_text(f"F 54 270\n{small} 270 270\n{large} 324 270\n")
            (folder/'cells.tsv').write_text("a F 0 0\nb F 648 0\nc F 702 0\n")
            masters = {"a": large, "b": small, "c": small}
            self.assertEqual(list(sites(folder, {}, masters, masters)),
                             [("a", 54, 0, "N"), ("b", 378, 0, "N")])

    def test_electrical_gradients(self):
        from types import SimpleNamespace
        from .aes import AES
        model = SimpleNamespace(rc=SimpleNamespace(drivers=torch.tensor([0])),
                                cap_rows=torch.tensor([0, 0]), cap_cols=torch.tensor([0, 1]),
                                cap_limits=tensor([2., 5.]), slew_offset=tensor([[20., 0.]]))
        p = tensor([.75, .25]).requires_grad_()
        slew = tensor([[310., 300.]]).requires_grad_()
        load = tensor([[4., 3.]]).requires_grad_()
        r = SimpleNamespace(slew=slew, load=load, wire=tensor([[0., 0.]]))
        violations = AES.violations(model, p, r)
        torch.testing.assert_close(violations, tensor([20., 1.5]))
        violations.sum().backward()
        torch.testing.assert_close(p.grad, tensor([2., 0.]))
        torch.testing.assert_close(slew.grad, tensor([[2., 0.]]))
        torch.testing.assert_close(load.grad, tensor([[.75, 0.]]))

    def test_hold_gap_after_sizing(self):
        from .hold import sites, BUFFER
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/'masters.tsv').write_text(f"F 54 270\nG 162 270\n{BUFFER} 270 270\n")
            (directory/'cells.tsv').write_text("a F 0 0\nb F 702 0\nc F 756 0\n")
            places = list(sites(directory, {"a": "G"}, ["a", "b", "c"]))
            self.assertEqual(places, [("a", 162, 0, "N"), ("b", 432, 0, "N")])

    def test_slew_repair_checks_all_alternatives(self):
        from types import SimpleNamespace
        from .aes_adam import repair_slew
        options = {"inv": ["weak", "medium", "strong"]}
        net = SimpleNamespace(nets=["n"], drivers={"n": ("inv", "Y")},
                              options=options, choices=options, index={"inv": 0})
        model = SimpleNamespace(slew_offset=tensor([[20., 0.]]),
                                evaluate=lambda p, mode: SimpleNamespace(slew=tensor([[310., 10.]])))
        objective = SimpleNamespace(net=net, models=[model],
                                    assess=lambda p, step: dict(loss=float(p @ tensor([4, 1, 2]))))
        history = []
        original = tensor([1, 0, 0])
        result = repair_slew(objective, original, history, 40)
        torch.testing.assert_close(result, tensor([0, 1, 0]))
        torch.testing.assert_close(original, tensor([1, 0, 0]))
        self.assertEqual(history[-1]['loss'], 1.)

    def test_position_bounds_and_site_alignment(self):
        from .position import center
        from .hold import sites, BUFFER
        src = tensor([[900., 0.], [0., 900.]])
        dst = tensor([[0., 900.], [900., 0.]])
        torch.testing.assert_close(center(src, dst, torch.zeros_like(src)), (src+dst)/2)
        xy = center(src, dst, tensor([[100., -100.], [-100., 100.]]))
        torch.testing.assert_close(xy, tensor([[900., 900.], [900., 900.]]))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'masters.tsv').write_text(f"F 54 270\n{BUFFER} 270 270\n")
            (folder/'cells.tsv').write_text("a F 0 0\nb F 1350 0\n")
            target = {"a": (853., 145.)}
            self.assertEqual(list(sites(folder, {}, ["a"], centers=target)),
                             [("a", 702, 0, "N")])

class RowMovement(unittest.TestCase):
    def test_pack(self):
        from .movement import pack
        self.assertEqual(pack([0, 2, 7], [4, 2, 1], 0, 8), [0, 4, 7])
        self.assertEqual(pack([2, 4], [4, 2], 0, 8), [1, 5])
        with self.assertRaises(ValueError):
            pack([0, 1], [3, 3], 0, 5)

    def test_density(self):
        from .movement import deposit
        xy = tensor([[.1, .4], [2.9, 1.8], [3.9, 3.9]]).requires_grad_()
        area = tensor([1., 2., 3.]).requires_grad_()
        def density(points, weights):
            return deposit(points, weights, tensor([1., 1.]), 4)
        torch.testing.assert_close(density(xy, area).sum(), area.sum())
        self.assertTrue(torch.autograd.gradcheck(density, (xy, area)))

    def test_fixed_obstacle(self):
        from .movement import Rows
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/'masters.tsv').write_text("S 54 270\nL 162 270\n")
            (d/'core.tsv').write_text("0 0 540 270")
            (d/'cells.tsv').write_text("a S 0 0 54 270 R0 0\nb S 54 0 108 270 R0 0\n"
                                       "fix S 216 0 270 270 R0 1\nc S 270 0 324 270 R0 0\n")
            choices = dict(a="L", b="L", c="L")
            rows = Rows(SimpleNamespace(directory=d, choices={i:["S","L"] for i in choices}))
            moves, stats = rows.legalize(choices, dict(a=0,b=0,c=-3))
            self.assertEqual(stats["reverted"], 1)
            self.assertNotIn("fix", moves)
            self.assertNotIn("c", moves)
            self.assertEqual(choices["c"], "L")
            choices = dict(a="L", b="L", c="S")
            moves, stats = rows.legalize(choices, dict(a=0,b=0,c=0), {"a"})
            self.assertEqual(choices, dict(a="L", b="S", c="S"))
            self.assertEqual(moves, {"b": 162})

    def test_move_source_timing(self):
        from .movement import write_moves
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"input.def"
            src = "    - gate M + SOURCE TIMING + PLACED ( 324 270 ) FS ;\n"
            path.write_text(src)
            write_moves(path, {"gate": 540})
            self.assertEqual(path.read_text(), src.replace("324", "540"))

    def test_movement_gradient(self):
        from .movement import Placement, prepare
        from .network import Network
        from .aes import AES
        from . import position
        d = Path(os.environ.get("DIFF_AES_EXPORT", ROOT / "runs/diffopt/aes"))
        if not (d/"TC_clocks.tsv").exists():
            self.skipTest("AES export unavailable")
        torch.set_num_threads(3)
        net = Network(d, movable=True)
        model = AES(net, "TC")
        position.prepare(model)
        place = Placement(net, model)
        prepare(model,place.order,place.rows)
        p = net.original
        q = p.new_zeros((model.regs,3))
        q[:,0] = 1.
        xy = p.new_zeros((model.regs,2))
        before = model.evaluate(p,"max")
        after = model.evaluate(p,"max",buffers=q,positions=xy,shifts=place.shift())
        torch.testing.assert_close(before.slack, after.slack)
        u = place.raw.detach().clone().fill_(.21)
        u *= place.active
        u.requires_grad_()
        def loss(t):
            return model.evaluate(p,"max",tau=.2,buffers=q,positions=xy,shifts=t).slack.sum()
        grad = torch.autograd.grad(loss(u),u)[0] * place.active
        delta = torch.zeros_like(u)
        delta[grad.abs().argmax()] = 1e-4
        with torch.no_grad():
            numerical = (loss(u+delta)-loss(u-delta))/2e-4
        self.assertGreater(grad.abs().max().item(),1e-3)
        torch.testing.assert_close(numerical, grad@delta/1e-4, rtol=1e-4, atol=1e-5)

        # Check a vertical timing derivative through both wire and buffer models.
        delta2 = torch.stack((u.detach(), u.detach()*.7), 1).requires_grad_()
        g = torch.autograd.grad(loss(delta2), delta2)[0][:,1] * place.active
        self.assertGreater(g.abs().max().item(), 1e-3)
        h = torch.zeros_like(delta2)
        h[g.abs().argmax(),1] = 1e-4
        with torch.no_grad():
            fd = (loss(delta2+h)-loss(delta2-h))/2e-4
        torch.testing.assert_close(fd, g@h[:,1]/1e-4, rtol=1e-4, atol=1e-5)

    def test_cross_rows(self):
        from .movement import Rows, write_moves
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/'masters.tsv').write_text("S 54 270\nL 162 270\n")
            (d/'core.tsv').write_text("0 0 324 540")
            (d/'cells.tsv').write_text("a S 0 0 54 270 R0 0\nb S 54 0 108 270 R0 0\n"
                                       "fix S 216 0 270 270 R0 1\ntap S 270 270 324 540 MX 1\n")
            rows = Rows(SimpleNamespace(directory=d, choices={i:["S","L"] for i in "ab"}))
            picked = dict(a="L", b="L")
            moves, stats = rows.legalize(picked, dict(a=[0., 5.], b=[0., 0.]), cross=True)
            self.assertEqual(moves, {"a": (0, 270, "FS")})
            self.assertEqual(stats["reverted"], 0)
            self.assertEqual(stats["crossed"], 1)
            path = d/"design.def"
            path.write_text("    - a L + PLACED ( 0 0 ) N ;\n")
            write_moves(path, moves)
            self.assertEqual(path.read_text(), "    - a L + PLACED ( 0 270 ) FS ;\n")


class SteinerBranches(unittest.TestCase):
    def test_hanan_and_nested_rewiring(self):
        from types import SimpleNamespace
        from .steiner import branches, connections
        tree = branches(0, [1,2], [(0,0),(4,3),(2,5)])
        self.assertEqual(tree[0], (-1, (0,0), (2,1), None, 0))
        f = SimpleNamespace(nodes=[("wire",p,t) for p,_,_,t,_ in tree],
                            pins={1:("a","A"),2:("b","D")})
        inputs,edits = connections(f,{0,1})
        self.assertEqual(inputs,{0:"wire",1:"diff_branch_0"})
        self.assertEqual(edits[f.pins[tree[1][3]]],("wire","diff_branch_1"))
        self.assertEqual(edits[f.pins[tree[2][3]]],("wire","diff_branch_0"))
        # A missing upstream placement must not leave a dangling branch.
        inputs,edits = connections(f,{1})
        self.assertEqual(inputs,{1:"wire"})
        self.assertEqual(len(edits),1)

    def test_aes_forest(self):
        from .steiner import Forest, Flow
        from .network import Network
        from .aes import AES
        from . import position
        d = Path(os.environ.get("DIFF_AES_EXPORT", ROOT/"runs/diffopt/aes"))
        if not (d/"TC_clocks.tsv").exists():
            self.skipTest("AES export unavailable")
        torch.set_num_threads(3)
        net = Network(d)
        model = AES(net,"TC")
        position.prepare(model)
        f = Forest(net,model)
        f.prepare(model)
        self.assertEqual(f.sink.unique().numel(), len(model.rc.sink))
        self.assertEqual(f.registers.numel(), model.regs)
        self.assertEqual(sum(len(flat) for _,flat in f.stages),f.count)
        q = net.original.new_zeros((f.count,3))
        q[:,0] = 1.
        xy = net.original.new_zeros((f.count,2))
        shift = net.original.new_zeros((len(net.options),2))
        flow = Flow(f,model,net.original,True,q,xy,shift)
        baseline,_ = model.rc.evaluate(net.original,True)
        torch.testing.assert_close(flow.load,baseline)
        # Upstream load is independent of all descendants after a hard insertion.
        j = next(j for j,(n,p,t) in enumerate(f.nodes) if p<0 and t is None
                 and n in net.drivers and f.reference[j]>500)
        child = next(k for k,(_,p,_) in enumerate(f.nodes) if p==j)
        q[j] = tensor([0.,1.,0.])
        buffered = Flow(f,model,net.original,True,q,xy,shift)
        q[child] = tensor([0.,0.,1.])
        nested = Flow(f,model,net.original,True,q,xy,shift)
        torch.testing.assert_close(buffered.load,nested.load)
        self.assertGreater((buffered.out_load[j]-nested.out_load[j]).abs().max().item(),0.)
        q[j] = tensor([.4,.35,.25])
        xy[j] = tensor([.35,-.21])
        def loss(u,v,w):
            result = model.evaluate(net.original,"max",tau=.2,buffers=u,positions=v,shifts=w)
            return result.slack.sum()+result.wire.sum()+result.load.sum()
        args = [x.requires_grad_() for x in (q,xy,shift)]
        grads = torch.autograd.grad(loss(*args),args)
        for k,g in enumerate(grads):
            self.assertTrue(torch.isfinite(g).all())
            direction = torch.zeros_like(g)
            if k == 0:
                direction[j] = tensor([-1.,1.,0.])
            elif k == 1:
                direction[j,g[j].abs().argmax()] = 1.
            else:
                direction.flatten()[g.abs().argmax()] = 1.
            analytic = (g*direction).sum()
            self.assertGreater(abs(float(analytic)),1e-6)
            with torch.no_grad():
                plus,minus = args.copy(),args.copy()
                plus[k] = args[k]+1e-4*direction
                minus[k] = args[k]-1e-4*direction
                numerical = (loss(*plus)-loss(*minus))/2e-4
            torch.testing.assert_close(analytic,numerical,rtol=1e-4,atol=1e-5)

    def test_tree_writer(self):
        from .steiner import insert
        from .hold import BUFFER
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/"masters.tsv").write_text(f"F 54 270\n{BUFFER} 270 270\n")
            (d/"cells.tsv").write_text("a F 0 0\nb F 2700 0\n")
            (d/"aes.def").write_text("""COMPONENTS 2 ;
END COMPONENTS
NETS 2 ;
    - n ( a Y ) ( b A ) ( b B ) + USE SIGNAL ;
    - out ( PIN out ) ( b Y ) + USE SIGNAL ;
END NETS
""")
            (d/"aes.v").write_text("""module example(output out);
 wire n;
 F a (.Y(n));
 F b (.A(n), .B(n), .Y(out));
endmodule
""")
            f = SimpleNamespace(nodes=[("n",-1,None),("n",0,1),("n",0,2),("out",-1,3)],
                                pins={1:("b","A"),2:("b","B"),3:("PIN","out")},
                                output_drivers={"out":("b","Y")})
            masters = dict.fromkeys([0,1,3],BUFFER)
            centers = {j:(300+400*j,135) for j in masters}
            placed = insert(f,SimpleNamespace(directory=d),d,{},masters,centers,{})
            self.assertEqual(len(placed),3)
            v = (d/"aes.v").read_text()
            self.assertIn(".A(diff_branch_1), .B(diff_branch_0), .Y(diff_branch_3)",v)
            self.assertIn("diff_buf_3 (.A(diff_branch_3), .Y(out))",v)
            self.assertIn("diff_buf_1 (.A(diff_branch_0), .Y(diff_branch_1))",v)
            design = (d/"aes.def").read_text()
            self.assertIn("NETS 5 ;",design)
            self.assertIn("( PIN out ) ( diff_buf_3 Y )",design)
            self.assertIn("( diff_buf_3 A ) ( b Y )",design)

    @unittest.skipUnless(torch.cuda.is_available(), "requires NVIDIA CUDA")
    def test_fused_branch_gradients(self):
        """Unaligned batches, shared parent gradients and extrapolated LUT values."""
        from types import SimpleNamespace
        from importlib.util import find_spec
        if find_spec("triton") is None or torch.cuda.get_device_capability() < (7, 0):
            self.skipTest("requires Triton and CUDA capability 7.0 or newer")
        from .branch_cuda import Stage
        from .propagate import TableBank
        from .steiner import Flow
        torch.manual_seed(7)
        def rand(*shape):
            return torch.rand(*shape, device="cuda", dtype=torch.float64)
        bank = TableBank()
        bank.lut = SimpleNamespace(interval=LUT.interval, x=tensor([[1.,2.,4.]]*8).cuda(),
                                  y=tensor([[2.,4.,6.,8.]]*8).cuda(),
                                  z=rand(8,3,4)*3)
        tables = bank.lut.x,bank.lut.y,bank.lut.z
        model = SimpleNamespace(bank=bank,branch_rows=torch.arange(8,device="cuda"))
        n = 137
        blocks = [(torch.arange(37,device="cuda"),torch.arange(37,device="cuda")%5),
                  (torch.arange(37,n,device="cuda"),torch.arange(n-37,device="cuda")%37)]
        s = (rand(5,2)*5).requires_grad_()
        data = torch.cat([rand(n,10),rand(n,4)*10,rand(n,3).softmax(1)],1).requires_grad_()
        flow = SimpleNamespace(model=model, direct=data[:,:2], up=data[:,2:6].reshape(n,2,2),
                               down=data[:,6:10].reshape(n,2,2),out_load=data[:,10:14].reshape(n,2,2),
                               q=data[:,14:])
        ref = torch.cat(Flow.reference(flow,s,blocks),1)
        fused = Stage.apply(s,data,tables,blocks)
        g = rand(n,4)
        torch.testing.assert_close(fused,ref,atol=1e-10,rtol=1e-10)
        torch.testing.assert_close(torch.autograd.grad(fused,(s,data),g),
                                   torch.autograd.grad(ref,(s,data),g),atol=1e-10,rtol=1e-10)


class JpegTiming(unittest.TestCase):
    def test_endpoint_calibration(self):
        from types import SimpleNamespace
        from .aes import AES
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/"TC_max_slack.tsv").write_text("r[1]/D -4\nr[1]/D 6\nout 7\nr[1]/RESETN 5\n")
            (d/"TC_min_slack.tsv").write_text("r[1]/D -2\n")
            model = AES.__new__(AES)
            model.net = SimpleNamespace(directory=d, design="jpeg", original=tensor([0.]))
            model.regs, model.corner = 1, "TC"
            model.endpoints = [r"r\[1\]/D", "out"]
            model.slack_offset = {}
            def evaluate(p, mode):
                raw = tensor([8., 11.]) + p
                return SimpleNamespace(slack=raw + model.slack_offset.get(mode, 0.))
            model.evaluate = evaluate
            model.calibrate_endpoints()
            model.calibrate_endpoints()
            change = tensor([1.]).requires_grad_()
            result = evaluate(change, "max").slack
            torch.testing.assert_close(result, tensor([-3., 8.]))
            result.sum().backward()
            torch.testing.assert_close(change.grad, tensor([2.]))
            self.assertGreater(evaluate(change, "min").slack[1], 1e5)
            (d/"TC_min_slack.tsv").write_text("")
            with self.assertRaisesRegex(ValueError, "Missing min"):
                model.calibrate_endpoints()

    def test_jpeg_routed_model(self):
        from .aes import AES
        from .network import Network
        from . import position, steiner
        directory = Path(os.environ.get("DIFF_JPEG_EXPORT", ROOT/"runs/diffopt/jpeg_clk"))
        if not (directory/"TC_max_slack.tsv").exists():
            self.skipTest("Set DIFF_JPEG_EXPORT to a JPEG OpenROAD export")
        torch.set_num_threads(3)
        net = Network(directory, movable=True, design="jpeg")
        self.assertEqual(len(net.constants), 68)
        self.assertFalse({net.drivers[n][0] for n in net.constants} & net.choices.keys())
        model = AES(net, "TC")
        position.prepare(model)
        forest = steiner.Forest(net, model)
        forest.prepare(model)
        self.assertEqual(model.clock.sta_mode, "compact")
        self.assertEqual(forest.registers.numel(), 4390)
        self.assertEqual(len(model.endpoints), 4416)
        self.assertEqual(forest.sink.unique().numel(), len(model.rc.sink))
        model.calibrate_endpoints()
        for mode, expected in [("max", [-483.733, -268377.023]), ("min", [-4.636, -83.833])]:
            result = model.evaluate(net.original, mode)
            self.assertTrue(torch.isfinite(result.slack).all())
            torch.testing.assert_close(result.metrics(), tensor(expected), atol=.1, rtol=1e-5)


class PrecisionTests(unittest.TestCase):
    @unittest.skipUnless(torch.cuda.is_available(), "requires NVIDIA CUDA")
    def test_fused_cell_lookup(self):
        from importlib.util import find_spec
        from .propagate import TableBank
        if find_spec("triton") is None or torch.cuda.get_device_capability() < (7, 0):
            self.skipTest("requires Triton and CUDA capability 7.0 or newer")
        torch.manual_seed(13)
        for dtype in (torch.float32, torch.float64):
            bank = TableBank()
            bank.lut = LUT([([1, 3, 4], [2, 3, 6, 8], list(range(12))),
                            ([0, 2, 5], [1, 4, 5, 9], [2, 7, 1, 6, 1, 4, 5, 6, 3, 8, 5, 1])])
            for key in ("x", "y", "z"):
                setattr(bank.lut, key, getattr(bank.lut, key).to("cuda", dtype))
            rows = torch.arange(137, device="cuda") % 2
            x, y, weight = (torch.randn(137, 3, device="cuda", dtype=dtype)*5+3).T
            x.requires_grad_()
            y.requires_grad_()
            def evaluate(fused):
                bank.fused = fused
                v = bank.lookup(rows, x, y)
                return (v, *torch.autograd.grad(v, (x, y), weight))
            tol = 2e-5 if dtype == torch.float32 else 1e-11
            torch.testing.assert_close(evaluate(True), evaluate(False), rtol=tol, atol=tol)

    def test_synchronous_macro_boundary(self):
        from .graph import levelize
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/"cells.tsv").write_text("ram ht_asap7_nyuzi_256x1\nb BUF\ng INV\n")
            (d/"pins.tsv").write_text("b A INPUT clk\nb Y OUTPUT n\nram r0_clk INPUT n\n"
                                      "ram Q OUTPUT q\ng A INPUT q\ng Y OUTPUT data\nram D INPUT data\n")
            with patch("diffopt.graph.candidates", return_value={}):
                levels, stats = levelize(d)
            self.assertEqual(levels, [("g",)])
            self.assertEqual(stats["macros"], 1)
            self.assertEqual(stats["clock_drivers"], 1)
