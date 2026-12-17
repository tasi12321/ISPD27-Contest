# 公開案例實驗結果

以同設計、同評分口徑比較。計時分數最高的 AES 設定是 compact FP64，顯存最低的是 compact FP32 融合版。JPEG 只有一組完整計時結果。[總表](../results/summary.csv) 和 [驗證方法](../results/README.md) 可用來重算分數。

## 本機競賽流程，含計時

| 設定 | 紀錄 | 顯存 MiB | 工具 s | 完整流程 s | 暫定分數 |
|---|---|---:|---:|---:|---:|
| Halfadder 教學 | [run1](../results/halfadder/run1/score.json) | — | 18.89 | 85.09 | -3.954642 |
| AES 單次 VT | [aes_run](../results/aes/aes_run/score.json) | — | 53.07 | 156.26 | -0.145934 |
| AES CRPR FP64 | [fast1](../results/aes/fast1/score.json) | 486.43 | 106.65 | 207.00 | 1.017958 |
| AES compact FP64 | [aes_compact1](../results/aes/aes_compact1/score.json) | 425.14 | 104.39 | 213.26 | 1.052917 |
| AES compact FP32 | [aes_fp32_1](../results/aes/aes_fp32_1/score.json) | 281.03 | 121.84 | 249.27 | 1.021407 |
| AES compact FP32 融合 | [aes_fp32_lut1](../results/aes/aes_fp32_lut1/score.json) | 239.49 | 123.16 | 229.47 | 1.026462 |
| JPEG compact FP64 | [jpeg_gpu1](../results/jpeg/jpeg_gpu1/score.json) | 2,151.74 | 215.70 | 439.28 | 1.178758 |

時間包含當時的主機負載，部分測試和其他工作重疊，每組各一次。aes_fp32_1 完成評分後外層 shell 報錯，原始 summary、計時檔和驗證紀錄已核對。後續 aes_fp32_lut1 完整腳本正常結束。

## 重繞後的時序

每欄按 BC、TC、WC 排列。負值越接近 0，違規量越小。點選記錄可查看 WNS、違規端點、電氣限制、功耗和面積。

| 記錄 | Setup TNS (ns) | Hold TNS (ns) | 新增 buffer | 移動 / 跨列 |
|---|---:|---:|---:|---:|
| [fast1](../results/aes/fast1/summary.csv) | -12.771 / -19.178 / -29.511 | -0.426 / -0.159 / -0.065 | 813 | 1196 / 31 |
| [aes_compact1](../results/aes/aes_compact1/summary.csv) | -12.422 / -19.068 / -29.577 | -0.466 / -0.168 / -0.074 | 786 | 1084 / 31 |
| [aes_fp32_1](../results/aes/aes_fp32_1/summary.csv) | -12.594 / -19.244 / -29.751 | -0.464 / -0.167 / -0.074 | 776 | 1084 / 31 |
| [aes_fp32_lut1](../results/aes/aes_fp32_lut1/summary.csv) | -12.536 / -19.185 / -29.653 | -0.467 / -0.167 / -0.074 | 777 | 1086 / 32 |
| [jpeg_gpu1](../results/jpeg/jpeg_gpu1/summary.csv) | -48.374 / -52.124 / -92.797 | -1.580 / 0.000 / 0.000 | 698 | 3695 / 202 |

### AES 的取捨

compact FP64 比 CRPR 省 12.6% 顯存，分數增加 0.034959。BC 和 TC 的 setup TNS 改善，WC 略差，三個角落的 hold TNS 都略差但沒有 hold 扣分。兩次最佳化得到不同設計，不能單獨歸因於 CRPR。FP32 融合相較 compact FP64 節省 43.7% 顯存，分數降低 0.026456。

### JPEG 的剩餘限制

相較 [原始設計](../../evaluator/reference_results/jpeg/baseline.csv)，BC、TC、WC 的 setup TNS 絕對值分別減少 74.84%、80.58%、79.04%。BC hold TNS 從 −5.162 ns 改善至 −1.580 ns，仍有 1,000 個違規端點，扣 0.193319 分。[最佳化摘要](../results/jpeg/jpeg_gpu1/optimization_summary.json) 顯示原地容不下的 1,307 個加大需求中，合法化保留 1,303 個。三個角落的 slew、電容、fanout 違規和全域繞線溢位皆為零。

## 早期 AES，時間扣分歸零

以下將 tool 與 flow 時間設為參考值，評分器標為 unverified_dummy。這些迭代有多項設定共同改變，適合作為開發歷史，不能當成單一變因消融。

| 階段 | 紀錄 | 新增 buffer | 分數（不計時） |
|---|---|---:|---:|
| 首次 sizing | [adam1](../results/aes/adam1/score.json) | — | 0.371921 |
| 加入電氣限制 | [adam2](../results/aes/adam2/score.json) | — | 0.362487 |
| 初版 hold 修復 | [adam3](../results/aes/adam3/score.json) | 47 | 0.576120 |
| 校準與離散修復 | [adam5](../results/aes/adam5/score.json) | 79 | 0.643550 |
| 聯合 buffer | [joint1](../results/aes/joint1/score.json) | 139 | 0.661695 |
| 連續 buffer 位置 | [pos1](../results/aes/pos1/score.json) | 137 | 0.664743 |
| 同列位移，超量回退 | [move2](../results/aes/move2/score.json) | 153 | 0.698555 |
| 同列位移，調整寬度 | [move3](../results/aes/move3/score.json) | 153 | 0.756280 |
| 跨列位移 | [xy1](../results/aes/xy1/score.json) | 152 | 0.757072 |
| Steiner 初版 | [tree1](../results/aes/tree1/score.json) | 807 | 1.009712 |
| Steiner 分支 | [tree2](../results/aes/tree2/score.json) | 813 | 1.022436 |

tree2 和 fast1 的重繞時序相同。兩者的分數差約 0.004478，等於 fast1 的 runtime 扣分。

## 校驗與規模

- [Halfadder 窮舉](../results/halfadder/validation.json) 的 36 組中，模型與實測第一名相同，Spearman 相關係數 0.9812。setup WNS 平均絕對誤差 0.033 ps。此案例參考時間是佔位值。
- [AES 初始誤差](../results/aes/accuracy.json) 每個角落有 691 個端點，未使用 compact 端點校準的 setup slack 平均絕對誤差為 2.612、2.746、3.452 ps。
- [Nyuzi 結構](../results/nyuzi/graph.json) 有 41 個組合邏輯層及 55 個 SRAM，無重繞分數。
- [GPU 核心量測](gpu_optimization.md) 與 [30 項回歸測試](../results/regression.txt) 分別檢查數值誤差和程式行為。
