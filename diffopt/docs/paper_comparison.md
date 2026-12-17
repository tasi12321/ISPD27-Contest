# 論文方法與 v0.1 的差距

對照使用者提供的 `iccad2026-final1133.pdf`，Yu-Hsiang Huang 等，*A Probabilistic Differentiable Framework for Simultaneous Post-Placement Buffering, Sizing, and Cell Movement*。以下章節及公式編號依該稿。PDF 未收入 Git。

**主要差距在每輪更新的電路、功耗梯度與訓練排程。** 目前已能聯合求解三類變數，但只有一次固定拓撲的 40 步訓練。單純把 `--steps` 改為 200 不會更新電路與重建 tensor。

## 排除 ISPD 2027 要求後的差異

| 依據 | 原文方法 | v0.1 實作與影響 |
|---|---|---|
| `3.1、圖 2 | 初始 OpenROAD ERC 修復，分階段更新 gate 和 buffer，最後由 OpenROAD 合法化 | 初始全域繞線估 RC，末段嘗試離散 slew 修復，自製跨列放置。最終交給 evaluator 驗證。 |
| `3.2，式 5、6、26 | 對合法 gate 候選作 softmax，以期望值參與計算並鼓勵離散化 | [候選與機率](../network.py) 和 [正規化懲罰](../aes_adam.py) 沿用這個結構。候選受可用庫、等價群組、單列高度、保護與禁用清單限制。 |
| `3.2.1，式 7、8 | 平滑合併競爭 arc，也平滑取 rise/fall 最差 slack | [傳播](../propagate.py) 訓練時使用 LSE，端點用硬最小值，另加經驗性的 shielding 修正。LSE 參數的單位與定義需先換算。 |
| `3.2.2，式 9–11 | 由 activity 和負載算 switching，依條件機率算 leakage，以表中心的代表能量近似 internal power | [Liberty 解析](../liberty.py) 只取不含 when 的 leakage。最終評分有動態功耗，最佳化缺少 switching 和 internal 的梯度。 |
| `3.3，式 12–19、27 | 一種低輸入電容 buffer，sigmoid 表示存在與相對座標，存在懲罰為 $4b(1-b)$ | [Steiner 模型](../steiner.py) 保留相對座標、機率負載及延遲混合，三類 softmax 選略過、BUFx2 或 BUFx3。懲罰改為三類機率的離散度。 |
| `3.3.3，式 20 | 對 buffer delay 和 slew 用 $F_1(S)+F_2(L)$ 回歸 | 直接用二維 NLDM 插值，Triton 只融合運算。回歸的擬合細節仍待驗證。 |
| `3.4，式 21–25 | 電場能量引導位置，bell density 引導大小與插入 | [位置模型](../movement.py) 採鏡射 FFT、九格 B-spline，另加重疊和位移成本，密度門檻固定 0.75。 |
| `4.2、4.4 | 多階段、分組學習率，電路重新初始化後重建 tensor | 同一 Adam 學習率 0.35，固定樹，選出離散檢查點後才實體修改。 |

## 原文排程，供 v0.2 驗證

| 階段 | 步數 | gate 學習率 | 密度懲罰比例 | 主要行為 |
|---|---:|---|---|---|
| 1 | 40 | 0.5 起 | 0.0001 → 0.005 | 降低初期插入影響，穩定位置 |
| 2 | 2 × 50 | 延續前階段 | 0.005 → 0.1 | 兩輪重建，位置步長縮至三分之一，密度門檻 0.8 |
| 3 | 60 | 重設為 0.25 | 0.01 → 3 | 一輪重建，抑制新增 buffer，門檻 0.9，bell 權重 4 |

原文初始位置步長為版圖長邊的 1%，buffer 學習率為 gate 的 5 倍。`4.2 通則列每步衰減 0.988，末階段另列 0.985。復現時應明記末階段採用的值，以及更新後的 Adam 狀態如何處理。

## 競賽適配與證據界線

- 本專案依 [ISPD 2027 設計說明](../../benchmarks/README.md) 與 [評分設定](../../evaluator/config/scoring_config.json) 納入 BC、TC、WC、hold 容忍值與計時。原論文採 ISPD 2026，不能直接比較分數。
- AES 的 clock class 展開和 compact 的端點校準都是本專案的實作選擇。式 7 沒有給出作者的 CRPR 資料結構，無法據此確定作者是否採用 CRPR。
- `4.1 和表 2 列 RTX 5090 32 GB、主機 377 GiB 和最大案例 bsg_chip_v2 的 1,378,521 cells。原文未提供顯存尖峰、浮點精度或反向傳播的儲存策略。詳見[顯存分析](memory_analysis.md)。
