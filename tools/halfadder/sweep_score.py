#!/usr/bin/env python3
# 對 runs/ha-sweep/*/eval/summary.csv 算分（runtime penalty 設為 0），輸出 runs/ha-sweep/ranking.csv 並印出前幾名。
import csv
import json
import os
import subprocess

ROOT = "/home/haoyu/ISPD2027/ISPD27-Contest"
SWEEP = ROOT + "/runs/ha-sweep"
REF = ROOT + "/evaluator/reference_results/halfadder"

# tool/flow 時間 = reference → runtime penalty = 0
rt = SWEEP + "/runtimes_zero_penalty.json"
json.dump({"tool_s": 1.0, "flow_s": 30.0, "reference_tool_s": 1.0, "reference_flow_s": 30.0}, open(rt, "w"))

rows = []
for name in sorted(os.listdir(SWEEP)):
    ev = f"{SWEEP}/{name}/eval"
    if not os.path.isfile(ev + "/summary.csv"):
        continue
    out = ev + "/score.json"
    if os.path.exists(out):
        os.remove(out)
    subprocess.run(["python3", ROOT + "/evaluator/score.py", "--allow-unverified",
                    "--baseline", REF + "/baseline.csv", "--reference", REF + "/resizer.csv",
                    "--candidate", ev + "/summary.csv", "--runtimes", rt, "--output", out],
                   check=True, capture_output=True)
    s = json.load(open(out))
    c = s["components"]
    legal = json.load(open(ev + "/legality.json"))["passed"]
    summ = {r["corner"]: r for r in csv.DictReader(open(ev + "/summary.csv"))}
    leak = sum(s["scenarios"][sc]["weight"] * s["scenarios"][sc]["weighted_terms"]["leakage_power"] for sc in s["scenarios"])
    dyn = sum(s["scenarios"][sc]["weight"] * s["scenarios"][sc]["weighted_terms"]["dynamic_power"] for sc in s["scenarios"])
    setup = c["ppa"] - leak - dyn
    rows.append({
        "name": name, "legal": legal, "score": round(s["score"], 6),
        "setup": round(setup, 6), "dyn_power": round(dyn, 6), "leak_power": round(leak, 6),
        "hold_pen": round(c["hold_penalty"], 6), "erc_pen": round(c["erc_penalty"], 6),
        "disp_pen": round(c["displacement_penalty"], 6), "ovf_pen": round(c["overflow_penalty"], 6),
        **{f"{k}_setup_wns_ps": round(float(summ[k]["setup_wns_ns"]) * 1000, 2) for k in ["BC", "TC", "WC"]},
        **{f"{k}_hold_wns_ps": round(float(summ[k]["hold_wns_ns"]) * 1000, 2) for k in ["BC", "TC", "WC"]},
    })

rows.sort(key=lambda r: -r["score"])
with open(SWEEP + "/ranking.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print(f"{len(rows)} 組，illegal: {sum(not r['legal'] for r in rows)}")
for r in rows[:15]:
    print(r)
