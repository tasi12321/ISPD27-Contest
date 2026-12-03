# Half adder（教學用，非官方 benchmark）

- Top module: `halfadder`。功能：`sum = a ^ b`、`cout = a & b`，輸入、輸出各夾一層 DFF。
- `DFFHQNx1` 只有 QN（反相）輸出，所以中間用 XNOR2 / OR2：
  `s_r.D = XNOR(~a,~b)`，`c_r.D = OR(~a,~b)`，輸出直接接 QN。
- 4 個 DFF + XNOR2x1 + OR2x2（全部 RVT），CTS 長出 3 顆 BUFx4（`clkbuf_*`），每列兩端有 TAPCELL。
- Core 3 列 × 53 site（2.862 × 0.81 um），functional utilization 74.8%；die 5.022 × 2.97 um（四周留 1.08 um）。
- Tracks 和 ORFS asap7 相同；PDN 也相同，只有 M6 strap offset 改成 0.1 um（core 太矮）。
- 空位很少：不移動其他 cell 的話，只有第 0 列右邊（7 site）和第 2 列左邊（6 site）放得下一顆 BUFx2（5 site）。
- Periods BC/TC/WC：80 / 95 / 145 ps。Setup / hold uncertainty：0 / 55 ps。
- vclk latency 43.5 ps（約等於 TC 實際的 clock insertion delay）。

## R0 狀態

| corner | setup WNS | setup 違規數 | hold WNS | hold 違規數 | 主要 hold 違規路徑 |
|---|---|---|---|---|---|
| BC | 0 | 0 | -39.9 ps | 6 | in→reg、reg→reg、reg→out 都有 |
| TC | -5.5 ps | 2 | -50.9 ps | 2 | in→reg（a→a_r、b→b_r） |
| WC | -7.2 ps | 2 | -67.4 ps | 2 | in→reg |

reg→reg 的 setup（TC/WC）和 hold（BC）落在同一條路徑上，彼此有取捨。

## 重新產生

```
openroad -exit tools/halfadder/gen_halfadder.tcl     # 從 tools/halfadder/halfadder_pre.v 產生 input.def
openroad -exit tools/halfadder/gen_halfadder_v.tcl   # 從 input.def 產生 input.v
```

`evaluator/reference_results/halfadder/`：`baseline.csv` 是 R0 的結果；`resizer.csv` 目前直接複製 baseline；
`runtimes.json` 的 reference 時間是佔位值。
