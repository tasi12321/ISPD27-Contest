# v0.1 實驗封存

[總表](summary.csv) 每列代表一次實驗。以 design 和 run 組合定位資料夾，例如 [AES compact](aes/aes_compact1/)。空欄代表未測量或不適用。各設計獨立計分，不用分數比較不同設計的難度。

| eligibility | 來源與用途 |
|---|---|
| design_and_runtime_checks_passed | 7 組本機競賽 evaluator 的計時與設計驗證結果，分數狀態為 provisional。halfadder 的參考時間是佔位值。 |
| unverified_dummy | 11 組早期 AES 實驗，用 [zero_penalty.json](aes/zero_penalty.json) 將兩個時間設為參考值，僅供同口徑比較。 |

## 如何核對

從 repo 根目錄執行 `python3 diffopt/results/verify.py`。只需 Python 標準函式庫與同版 evaluator。腳本比對評分輸入 SHA-256、紀錄狀態、摘要欄位和計時，再呼叫原評分函式重算全部數值分數。若更換 scoring config 或 reference，雜湊檢查會失敗。

封存前已用完整本機輸出檢查 18 組設計憑證，其中 7 組另驗計時。每組保留原始 summary.csv、legality.json，計時組另含 runtimes.json 與 runtime_validation.json。score.json 只將輸入位置轉成相對於 repo 的歷史路徑。原始 DEF、Verilog、ODB、SPEF、路由與中間 tensor 不在 Git，單靠這裡的檔案無法重新驗證實體合法性、等價性或核發計時憑證。完整驗證需重新執行 run_submission.py。

optimization_summary.json 來自工具的 result.json、trial.json 或 adam.json。Adam 保留迭代摘要、最佳步、顯存、移動和插入數，省略完整元件與接線清單。history 中的時序為模型預測（ps），summary.csv 是重繞結果（ns）。歷史檔沒有記錄的欄位不補推測值。

[GPU](gpu/) 是核心測量，與完整計時分開。JPEG 使用排除無約束輸出 hold 的 jpeg_prec2。另有 [Halfadder 窮舉](halfadder/validation.json)、[AES 誤差](aes/accuracy.json)、[Nyuzi 結構](nyuzi/graph.json) 和 [本次 30 項測試](regression.txt)。
