# 系統架構與資料流

[首頁](../README.md) · [演算法](algorithm.md) · [實驗資料](../results/README.md)

## 一次計時提交

```mermaid
flowchart TD
    A[原始 DEF、Verilog、SDC 與 ASAP7] --> B[OpenROAD 載入與全域繞線]
    B --> C[OpenDB 接線與位置、SPEF、OpenSTA 報表]
    C --> D[CPU 建圖、候選與 Liberty 表格]
    D --> E[GPU 建立三角落模型與固定拓撲]
    E --> F[逐角落累積 setup 與 hold 梯度]
    F --> G[Adam 更新與離散檢查]
    G -->|尚未結束| F
    G -->|最佳檢查點| H[CPU 修復、合法化與插入]
    H --> I[候選 DEF 與 Verilog]
    I --> J[官方等價與合法性檢查、重繞、MCMM]
    J --> K[summary.csv 與計時憑證]
    K --> L[score.py 暫定分數]
```

`wsl_timed.sh` 在同一容器啟動 [run_submission.py](../../evaluator/run_submission.py) 和 [score.py](../../evaluator/score.py)。工具時間含原始設計匯出、建模、編譯、最佳化及寫檔。完整時間另含 evaluator。單獨跑 Python 模型不會產生經驗證的計時分數。

## 實作分工

| 邊界 | 原始碼 | 產物與不變條件 |
|---|---|---|
| 入口 | [run.sh](../run.sh)、[extract.tcl](../extract.tcl)、[reference.tcl](../reference.tcl) | 依 top 分派，從原始設計取得位置、線路與時鐘。Nyuzi 在結構匯出後停止。 |
| CPU 建圖 | [graph.py](../graph.py)、[network.py](../network.py)、[circuit.py](../circuit.py) | 切開暫存器與時鐘樹，檢查多重驅動、組合迴路與 SPEF 接線。保留可替換 master 的對應順序。 |
| 時序編譯 | [liberty.py](../liberty.py)、[propagate.py](../propagate.py)、[aes.py](../aes.py) | 每角落各自建立 RC、查表與時序邊界。共用候選索引，浮點資料可選 32 或 64 位元。 |
| 可微分聯合最佳化 | [aes_adam.py](../aes_adam.py)、[steiner.py](../steiner.py)、[movement.py](../movement.py) | 訓練 sizing、buffer 存在和位置、cell 位移。實驗期間固定樹的父子關係。 |
| GPU | [branch_cuda.py](../branch_cuda.py) | Triton 分支傳播與可選查表。PyTorch 提供對照路徑。 |
| 離散輸出 | [hold.py](../hold.py)、[movement.py](../movement.py)、[steiner.py](../steiner.py) | 以合法寬度重新排列，找可放 buffer 的空隙，同步修改 DEF、Verilog。 |

Halfadder 走 [optimize.py](../optimize.py) 和 [timing.py](../timing.py) 的小電路路徑，另以 [validate.py](../validate.py) 比較窮舉表。其排名不代表大型電路的時序精度。

## 模型值與評估值

`adam.json` 中每五步檢查一次離散 master 和 buffer 選擇，位置仍為連續值。最後選中的設計經過 row packing、修復及放置後會改變。分析模型誤差時，需同時核對 `movement`、實際插入數和 evaluator 的 `summary.csv`。起始端點經校準的誤差不能用來衡量新設計的預測能力。
