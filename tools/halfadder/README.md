# halfadder 產生腳本

產生 `benchmarks/halfadder/` 的 `input.def` 和 `input.v`。在 repo 根目錄、容器裡執行：

```
openroad -exit tools/halfadder/gen_halfadder.tcl     # halfadder_pre.v -> input.def
openroad -exit tools/halfadder/gen_halfadder_v.tcl   # input.def -> input.v
```

- `halfadder_pre.v`：手寫的 CTS 前 netlist
- `gen_halfadder.tcl`：floorplan、tapcell、PDN、placement、CTS，寫出 DEF
- `gen_halfadder_v.tcl`：讀回 DEF 寫 Verilog（不含 VDD/VSS port 和 TAPCELL）

## Sizing / VT swap 最佳解（`best/`）

只用 sizing、VT swap、輸入 pin swap，不移動 cell，窮舉 144 組並用官方 `eval.sh` 評估（2026-12-04）。

- 能改的只有 `u_or`、`u_xnor`：DFF 是 clock sink、clkbuf 是 clock cell，都被 legality 鎖住。
- 候選：OR2x2/OR2x4 × L/R/SL × pin swap，XNOR2x1/XNOR2x2 × L/R/SL × pin swap。
  OR2x6 放不下；`XNOR2xp5` 符合 `*xp*`，被 legality 禁用。
- **最佳解：`u_or` 維持 OR2x2_R，`u_xnor` 換成 XNOR2x2_L，不做 pin swap**。
  score 從 R0 的 −4.2748 變成 **−2.9685**（runtime penalty 設為 0，權重是 provisional）。
  - setup：TC/WC 的違規全部修好，+1.3335
  - leakage −0.027、dynamic power −0.0002
  - hold penalty 4.2748 在 144 組都一樣：最差的 hold 路徑是 in→reg 和 reg→out，上面沒有組合邏輯，sizing 改不到
- 能把 setup 完全修好的組合共有 13 種，差別只在 leakage；用到 SL 的都會被 leakage 拖垮。
- `best/`：`halfadder.def`、`halfadder.v`（解）、`summary.csv`、`score.json`、`legality.json`（官方 eval 的結果），以及 `ranking.csv`（144 組依 score 排序）。

重現（要在容器裡跑 eval，約 30 分鐘，輸出到 `runs/ha-sweep/`，`runs/` 已加進 .gitignore）：

```
python3 tools/halfadder/sweep_gen.py        # 產生 144 組 DEF/V
bash tools/halfadder/sweep_eval.sh          # 容器內：逐組跑 eval.sh（同時 6 組）
python3 tools/halfadder/sweep_score.py      # 算分（runtime penalty = 0），寫出 runs/ha-sweep/ranking.csv
```
