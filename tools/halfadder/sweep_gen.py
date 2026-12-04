#!/usr/bin/env python3
# 產生 halfadder 的 sizing + VT swap + 輸入 pin swap 全組合（144 組）到 runs/ha-sweep/<名稱>/。
# u_or：OR2x2 / OR2x4 × L/R/SL × pin swap；u_xnor：XNOR2x1 / XNOR2x2 × L/R/SL × pin swap。
# 原位替換（origin 不變），只改 master 名稱和 a_n / b_n 接到 A 或 B。
import itertools
import os

ROOT = "/home/haoyu/ISPD2027/ISPD27-Contest"
DEF = open(ROOT + "/benchmarks/halfadder/input.def").read()
V = open(ROOT + "/benchmarks/halfadder/input.v").read()

OR_V = " OR2x2_ASAP7_75t_R u_or (.A(a_n),\n    .B(b_n),\n    .Y(cout_n));"
XN_V = " XNOR2x1_ASAP7_75t_R u_xnor (.B(b_n),\n    .Y(sum_n),\n    .A(a_n));"
assert V.count(OR_V) == 1 and V.count(XN_V) == 1

for or_m, or_vt, or_s, xn_m, xn_vt, xn_s in itertools.product(
        ["OR2x2", "OR2x4"], ["L", "R", "SL"], [0, 1],
        ["XNOR2x1", "XNOR2x2"], ["L", "R", "SL"], [0, 1]):
    or_cell = f"{or_m}_ASAP7_75t_{or_vt}"
    xn_cell = f"{xn_m}_ASAP7_75t_{xn_vt}"
    name = f"{or_m}_{or_vt}_s{or_s}__{xn_m}_{xn_vt}_s{xn_s}"
    oa, ob = ("b_n", "a_n") if or_s else ("a_n", "b_n")
    xa, xb = ("b_n", "a_n") if xn_s else ("a_n", "b_n")

    v = V.replace(OR_V, f" {or_cell} u_or (.A({oa}),\n    .B({ob}),\n    .Y(cout_n));")
    v = v.replace(XN_V, f" {xn_cell} u_xnor (.B({xb}),\n    .Y(sum_n),\n    .A({xa}));")

    d = DEF.replace("- u_or OR2x2_ASAP7_75t_R ", f"- u_or {or_cell} ")
    d = d.replace("- u_xnor XNOR2x1_ASAP7_75t_R ", f"- u_xnor {xn_cell} ")
    d = d.replace("- a_n ( u_xnor A ) ( u_or A ) ( a_r QN )",
                  f"- a_n ( u_xnor {'B' if xn_s else 'A'} ) ( u_or {'B' if or_s else 'A'} ) ( a_r QN )")
    d = d.replace("- b_n ( u_xnor B ) ( u_or B ) ( b_r QN )",
                  f"- b_n ( u_xnor {'A' if xn_s else 'B'} ) ( u_or {'A' if or_s else 'B'} ) ( b_r QN )")

    out = f"{ROOT}/runs/ha-sweep/{name}"
    os.makedirs(out)
    open(out + "/halfadder.def", "w").write(d)
    open(out + "/halfadder.v", "w").write(v)
    print(name)
