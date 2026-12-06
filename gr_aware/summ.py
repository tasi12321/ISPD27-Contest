# Usage: python3 gr_aware/summ.py runs/sb-aes runs/gr-B-aes ...
# One row per run: score (real and with runtime penalty zeroed), components
# (score = ppa - sum of penalties; a negative penalty is a bonus),
# tool runtime, per-scene setup/hold WNS/TNS from the evaluator (ps), and the
# tool's own last TOOLTIMING line per scene (from tool.log) for comparison.
import csv, json, sys
from pathlib import Path

for run in map(Path, sys.argv[1:]):
    ev = run / "evaluation"
    score = json.loads((ev / "score.json").read_text())
    comp = score["components"]
    rt = json.loads((ev / "runtimes.json").read_text())
    legal = json.loads((ev / "legality.json").read_text())["passed"]
    print(f"== {run.name}  legal={legal}  score={score['score']:.4f}  "
          f"zero_rt={score['score'] + comp['runtime_penalty']:.4f}  tool={rt['tool_s']:.0f}s")
    print("   " + "  ".join(f"{k}={v:.4f}" for k, v in comp.items()))
    tool = {}
    log = run / "tool.log"
    if log.exists():
        for line in log.read_text(errors="replace").splitlines():
            if line.startswith("TOOLTIMING"):
                w = line.split()
                tool[w[2]] = (w[1], dict(zip(w[3::2], map(float, w[4::2]))))
    for row in csv.DictReader((ev / "summary.csv").open()):
        sc = row["corner"]
        s = (f"   {sc:8s} setup {float(row['setup_wns_ns'])*1e3:8.1f} {float(row['setup_tns_ns'])*1e3:10.1f}"
             f"  hold {float(row['hold_wns_ns'])*1e3:7.1f} {float(row['hold_tns_ns'])*1e3:8.1f}"
             f"  slew {float(row['slew_violation_sum_ps']):7.1f}  disp {float(row['average_displacement_um']):.4f}")
        if sc in tool:
            tag, t = tool[sc]
            s += (f"  | tool[{tag}] setup {t['setup_wns']:8.1f} {t['setup_tns']:10.1f}"
                  f"  hold {t['hold_wns']:7.1f} {t['hold_tns']:8.1f}")
        print(s)
