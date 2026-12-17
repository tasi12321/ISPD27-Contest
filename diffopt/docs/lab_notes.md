# v0.1 開發實驗筆記

本頁依實作順序保留歷史設定，早期命令和限制只適用各節描述的版本。現行入口見[首頁](../README.md)，跨版本數值見[實驗報告](experimental_results.md)。

教學用 halfadder 支援三個 corner 的 sizing 和 VT 選擇。AES 與 JPEG 的單時鐘功能模式支援 BC、TC、WC 的 setup 和 hold 分析，可以用 GPU Adam 聯合最佳化尺寸、VT、buffer 與二維位置，並在輸出前執行跨列合法化。AES 另支援單次梯度引導的 VT 替換。

## 重跑

從 repo 根目錄，在競賽容器 `udxs/ispd27:v2` 內執行。使用容器內的 Python 及 PyTorch，在 CPU 做 float64 計算。官方 evaluator 需要 OpenROAD、Yosys 和 Kepler Formal。

```bash
unset OPENROAD_EXE
export PATH=/install/OpenROAD/bin:/opt/oss-cad-suite/bin:$PATH
mkdir -p runs/diffopt
bench=aes  # 或 halfadder
run=runs/diffopt/check1
python3 evaluator/run_submission.py "$bench" "$run" -- bash diffopt/run.sh
ref=evaluator/reference_results/$bench
ev=$run/evaluation
python3 evaluator/score.py --baseline "$ref/baseline.csv" --reference "$ref/resizer.csv" \
  --candidate "$ev/summary.csv" --runtimes "$ev/runtimes.json" --output "$ev/score.json"
```

每次請換新的 run 目錄。輸出在 `tool/<bench>.def` 與 `tool/<bench>.v`，中間資料在 `tool/diffopt.*/export/`。最佳化紀錄在同一工作目錄下的 `result/trial.json`（AES）或 `result/result.json`（halfadder）。

## 分開驗證

以下指令中，只有匯出需要 OpenROAD。已有匯出檔時可以直接從 graph 或 optimize 開始。optimize 的輸出目錄必須尚未存在。

```bash
bash diffopt/extract.sh halfadder runs/diffopt/ha
bash diffopt/extract.sh aes runs/diffopt/aes
python3 -m diffopt.graph runs/diffopt/aes
python3 -m diffopt.aes_validate runs/diffopt/aes --output runs/diffopt/accuracy.json
python3 -m diffopt.aes_trial runs/diffopt/aes runs/diffopt/vt_trial --limit 128
python3 -m diffopt.optimize runs/diffopt/ha runs/diffopt/trial1
python3 -m diffopt.validate runs/diffopt/ha runs/diffopt/trial1/result.json
python3 -m unittest diffopt.test_diffopt -v
```

若匯出目錄不同，可用 `DIFF_EXPORT` 和 `DIFF_AES_EXPORT` 指定測試位置。缺少匯出檔時，對應的整合測試會跳過。兩個獨立測試檢查 LUT 內外插和分支 RC 的負載梯度。

## 模型和限制

1. `extract.tcl` 沿用 `gr_aware/load.tcl` 的 MCMM、clock protection 和 global routing 設定。輸出 cell、pin、master 尺寸、SPEF 及各 corner 的 max/min timing reports。報告每個 path group 上限 1,000 條，每個 endpoint 上限 16 條。AES 分層使用全部連線，不依賴報告中的路徑抽樣。
2. `circuit.py` 從官方等價表、禁止替換規則和下一顆 cell 的位置篩選候選。限同高度、原位、更換 master，不含 pin swap。原 master 在候選索引 0。寫回時只替換原始 DEF 和 Verilog 中的 master 名稱。
3. `timing.py` 針對單層 register-to-register 路徑保留 OpenSTA 的 clock slew、skew、uncertainty 和 CRPR。用固定的原始 SPEF 拓撲和機率加權的 pin cap 重算 Elmore delay，再查 Liberty 的 clock-to-Q、cell delay、slew 及 setup/hold constraints。涵蓋 BC、TC、WC 的 rise/fall。原始 I/O 路徑不經可調 gate，直接保留 OpenSTA slack。模型僅解析此例所需的 ASAP7 Liberty 格式。
4. `optimize.py` 用 softmax、Adam 和逐步加強的離散化 penalty。每遇到新的 argmax 組合就以離散模型重新計分，最後保留其中 loss 最小者。最後一步的機率可能偏向另一組。目標使用 provisional setup/hold 權重、1 ps 的 setup 正規化下限及以原始設計功耗正規化的 Liberty leakage 近似。尚未建模 dynamic power、buffer、移動或重繞後的 RC 變化。
5. `validate.py` 獨立讀取既有窮舉表，比較 36 組固定 pin 的候選。最佳化過程不讀取該表。現有排名採用 runtime penalty 歸零的分數。hold WNS 由不變的 I/O 路徑主導，不能用它判斷可調路徑的 hold 預測精度。

## Halfadder 實測

100 次 Adam 更新共造訪 4 組離散解。最佳解保留 OR2x2_R，將 XNOR2x1_R 換成 XNOR2x2_L。36 組預測排名與窮舉結果的 Spearman 相關係數為 0.9812。三個 corner 共 108 筆 setup WNS 與窮舉表的平均絕對誤差為 0.033 ps，最大為 0.173 ps。表內 WNS 精度為 0.01 ps，包含截為 0 的無違規案例。

| Corner | 原始 setup WNS (ps) | 最終 setup WNS (ps) | 最終 hold WNS (ps) |
|---|---:|---:|---:|
| BC | 0 | 0 | −39.93 |
| TC | −5.46 | 0 | −50.89 |
| WC | −7.18 | 0 | −67.44 |

官方 evaluator 重新繞線後，三個 corner 的 setup TNS 均為 0，合法性和等價驗證通過。工具耗時 18.89 秒，完整流程 85.09 秒。含 runtime 的 provisional score 為 −3.954642，扣除 runtime 影響後為 −2.968525。halfadder 的 runtime reference 是佔位值。

## AES 多層時序

`network.py` 讀入 15,990 個 instances 和 15,846 條一般 nets。14,707 個組合邏輯元件分為 20 層，14,430 個有多個候選。候選排列成一維向量，以 instance 為單位做 softmax。236 條未出現在 SPEF 的 net 全是未連接負載的 HA 輸出。載入器會拒絕缺少 SPEF 的有負載資料 net。

- `propagate.py` 分別計算 rise、fall。先在每個候選中對 conditional arcs 取早或晚的極值，再依機率加權，最後依輸出 transition 合併各輸入。查表共用 Liberty 資料。前向可選硬極值或平滑極值。
- `aes.py` 使用原始 AES 的單時鐘 SDC 參數與 OpenSTA 傳播時鐘結果。依 capture clock 的共用路徑修正值分組，在合併前修正各 launch arrival。外部 IO 使用獨立的虛擬時鐘。合併同 leaf 的時鐘會忽略 leaf 到單一暫存器的額外共用線段。
- `reference.tcl` 另存每個輸出 pin 的時序與 691 個 endpoint 的 slack。早期僅用於驗證，後續版本也用於 slew 及 compact 端點校準。時序模型讀取的時鐘檔只有時鐘訊號的數值。原先的 JSON 路徑報告不參與 AES 的資料路徑計算。
- 在固定 SPEF 上用 shared resistance 重算輸入電容變化的 Elmore delay。為了近似高負載線路的有效電容，對 gate delay 減去平均 sink Elmore delay 的一半，上限為 output slew 的 35%。這是根據 AES TC 誤差選用的經驗修正，`evaluate(..., shielding=False)` 可關閉。尚未驗證跨設計泛化能力。
- `aes_trial.py` 在原始 one-hot 狀態計算候選機率的方向導數。以各 corner 的 setup TNS 和 0.1 倍 hold TNS 做正規化，預設挑最多 128 個同尺寸的 VT 替換。這一輪沒有 power 和 ERC 目標，也沒有跑 Adam。候選輸出交給官方 evaluator 重繞及驗證。

### 原始 AES 的模型誤差

每個情境比對 691 個 endpoint，並在第一層選一個梯度絕對值最大的原始 master logit，以中央差分檢查端到端梯度。六項梯度檢查都通過。逐層資料在 `accuracy.json` 中，level 0 代表暫存器輸出。

| Corner | 分析 | Slack MAE (ps) | WNS 絕對誤差 (ps) | TNS 相對誤差 |
|---|---|---:|---:|---:|
| BC | setup | 2.612 | 1.444 | 0.53% |
| TC | setup | 2.746 | 1.539 | 1.69% |
| WC | setup | 3.452 | 4.375 | 2.00% |
| BC | hold | 0.325 | 0.120 | 3.97% |
| TC | hold | 0.326 | 0.092 | 0.55% |
| WC | hold | 0.392 | 0.018 | 2.32% |

仍有局部誤差，WC setup 的單一 endpoint 最大誤差約 51.7 ps。多輸出 HA 目前只計算 A/B 至 CON、SN 的直接 arcs，尚未傳播 CON 至 SN 的內部路徑。此原型預測的變化仍須用重新繞線後的數據確認。

### AES 單輪 VT 實測（2026-12-17）

用 `run_submission.py` 和 `score.py` 完整驗證。兩個設計檔與獨立執行 `aes_trial.py` 的輸出逐位元組一致。官方流程確認 128 顆 master 更換，0 位移、0 overflow，等價及合法性檢查皆通過。

| Corner | 原始 setup TNS (ns) | 重繞後 setup TNS (ns) | 改善 | 原始 hold TNS (ns) | 重繞後 hold TNS (ns) |
|---|---:|---:|---:|---:|---:|
| BC | −32.352 | −28.678 | 11.35% | −1.37975 | −1.37899 |
| TC | −44.545 | −38.842 | 12.80% | −0.22677 | −0.09401 |
| WC | −65.487 | −56.724 | 13.38% | −0.06811 | −0.00006 |

工具 53.07 秒，完整流程 156.26 秒。provisional score 為 −0.145934，其中 PPA 0.178386，hold penalty 0.411905。BC hold WNS 仍為 −18.568 ps，WC 仍有 79 個 slew 違規。Leakage 在各 corner 增加約 1.3–1.6%。VT 變更後的 WC setup WNS 預估為 −383.28 ps，重繞後為 −410.57 ps。原始設計的精度不能直接套用到更換 cell 後的設計。

## AES 的 CUDA 測試

先用 OpenROAD 容器匯出 AES，再用能看見 GPU 的 PyTorch 環境從 repo 根目錄執行。若使用本機的獨立環境，請將下方的 `python3` 換成 `runs/diffopt/cu118/bin/python`。第二個指令需要新的輸出目錄。

```bash
python3 -m diffopt.benchmark runs/diffopt/aes --output runs/diffopt/gpu.json
python3 -m diffopt.aes_trial runs/diffopt/aes runs/diffopt/gpu_trial --device cuda
```

`aes_trial` 預設仍用 CPU。指定 CUDA 時，模型在 CPU 建構，再將三個 corner 的 RC、Liberty LUT、時鐘、索引與候選張量搬到顯卡。在 GPU 完成時序與梯度計算後，將梯度一次傳回 CPU 排序並寫出 DEF/V。缺少 CUDA 時會報錯。

`benchmark` 使用相同 PyTorch 版本及 float64，比對 CPU 三執行緒與單張 GPU。每輪包括 BC、TC、WC 的 setup、hold，共六次前向與反向計算。每個裝置先暖機一輪，預設取後三輪中位數。GPU 計時前後同步，排除 OpenROAD、建模、搬移靜態張量和檔案輸出。報告列出所有 endpoint slack 和 logit 梯度的最大絕對差。顯存數字來自 PyTorch allocator，未包含 CUDA context。

### GTX 1650 Ti 實測

2026-12-17 在主機 Python 3.10、PyTorch 2.6.0+cu118、CUDA 11.8 上跑 AES。三輪中位數為 CPU 1.768 秒、GPU 0.641 秒，計算部分加速 2.76 倍。PyTorch 顯存尖峰為 281.52 MiB，保留量尖峰 314 MiB。最大 slack 差為 4.55e-13 ps，最大 logit 梯度差為 5.68e-12。實測使用主機 GPU，競賽容器只用於取得 AES 匯出資料。完整流程的加速比尚未量測。

## AES 聯合 sizing 與 VT

`aes_adam.py` 共用一組 logits，在原始位置可容納的等價 master 中同時選驅動強度和 VT。預設執行 40 步 Adam，初始 master 的 logit 為 4，學習率為 0.35。每 5 步和最後一步都轉成實際 cell，選擇離散目標值最小的設計。若沒有優於原始設計的組合，程式會明確停止。

```bash
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/aes runs/diffopt/adam_trial --device cuda
# 在能使用 OpenROAD 和 Kepler Formal 的競賽容器執行
bash evaluator/eval.sh aes runs/diffopt/adam_eval \
    --def runs/diffopt/adam_trial/aes.def --verilog runs/diffopt/adam_trial/aes.v
```

`adam.json` 包含每次離散評估的 WNS/TNS（ps）、最佳步數、變更清單及耗時。若同一環境可以同時使用 PyTorch 和 OpenROAD，可用以下方式啟動計時流程。現有 VT 單輪實驗仍是 `run.sh` 的預設行為，未指定裝置時使用 CPU。

```bash
DIFF_AES_METHOD=adam DIFF_DEVICE=cuda python3 evaluator/run_submission.py aes runs/diffopt/adam_timed -- bash diffopt/run.sh
```

目標函數採用 provisional 的三個 corner 權重和 hold 容忍度。setup WNS 和 TNS 以模型對原始設計的預測做正規化。漏電使用各候選的 Liberty 無條件值加權估算。各分析的梯度累積至機率向量後只需一次 softmax 反向傳播。訓練過程逐步提高論文式 (26) 的離散化懲罰，固定 master 不參與此項。首次實驗未最佳化動態功耗、ERC、buffer 或 cell 位置。後續增加的限制與修復方式見下節。

### AES 首次 GPU 實驗

GTX 1650 Ti 執行 40 步，最佳離散解在第 40 步。建模耗時 25.40 秒，最佳化與輸出耗時 33.49 秒，PyTorch 顯存尖峰 294 MiB。共變更 4,553 顆 cell，其中 792 顆改變驅動強度，3,761 顆僅替換 VT。

官方 evaluator 重繞後通過合法性與等價性檢查。下表為 setup TNS，單位 ns，越接近零越好。

| Corner | 原始 | 128 顆 VT | Adam |
| --- | ---: | ---: | ---: |
| BC | -32.352 | -28.678 | -21.216 |
| TC | -44.545 | -38.842 | -28.349 |
| WC | -65.487 | -56.724 | -41.229 |

主機執行 GPU，容器執行 evaluator，未取得競賽計時。統一排除 runtime 項後，128 顆 VT、Adam 和既有 A2 的暫估分數分別為 -0.1835、0.3719、0.7659。Adam 的 hold 扣分為 0.2830，WC 仍有 29 個 slew 違規。實驗紀錄位於 runs/diffopt/adam1/adam.json、runs/diffopt/adam1_eval/summary.csv 和 runs/diffopt/adam1_score_no_runtime.json。

### AES 電氣限制和 hold 修復

目前 Adam 版本對低於 −8 ps 的 hold slack 另外累加懲罰。slew 以原始 OpenSTA 輸出腳位數值加上模型預測的變化量估計，再沿 RC 網路推算接收腳位的 slew。最大 transition 為 320 ps。負載上限取自 Liberty 的 max_capacitance。選好離散解後，程式對預估輸出 slew 大於 315 ps 的驅動器逐一試換合法 master，以三個 corner 的模型總損失決定是否保留。

以下命令啟用額外的 hold 修復。在 run.sh 可設定 DIFF_AES_METHOD=adam 和 DIFF_REPAIR_HOLD=1。

```bash
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/aes runs/diffopt/hold_trial --device cuda --repair-hold
```

hold.py 使用三個 corner 的 BUFx2 RVT 延遲表，估算在每個暫存器 D 腳前插入一顆 buffer 的效果。保留原有上游 RC，假設新增短線電容 0.3 fF。對低於 −6 ps 的 hold slack 計算可改善量，扣除預估 setup 違規增量的 2%。淨改善超過 0.5 ps 時，依改善量排序，在距暫存器 2700 DBU 以內的同高度空位放置。這些參數是 AES 實驗設定。此階段採離散選擇，尚未與 Adam 共同訓練，也沒有移動既有 cell。adam.json 的 history 是插入前的模型結果，placements 記錄新增 buffer 的接收端與座標。插入後時序應以 evaluator 重繞結果為準。

#### 重繞實測

| 版本 | 新增 buffer | BC hold WNS (ps) | WC slew 違規數 | hold 扣分 | 排除 runtime 的暫估分數 |
|---|---:|---:|---:|---:|---:|
| adam1，首次實驗 | 0 | −18.137 | 29 | 0.2830 | 0.3719 |
| adam2，加入限制，未校正 slew | 0 | −18.269 | 34 | 0.2756 | 0.3625 |
| adam3，初版 hold 修復 | 47 | −11.770 | 34 | 0.0590 | 0.5761 |
| adam5，校正 slew、離散修復及調整 hold 餘裕 | 79 | −6.535 | 0 | 0 | 0.6435 |

adam5 的 BC、TC、WC setup TNS 分別為 −22.271、−29.281、−42.327 ns。三個 corner 的 hold 違規端點仍有 92、50、28 個，WNS 和 TNS 都在計分容忍範圍內。合法性、等價性檢查通過。詳見 runs/diffopt/adam5_eval/summary.csv 和 runs/diffopt/adam5_score_no_runtime.json。

### GPU 聯合訓練 buffer、尺寸和 VT

```bash
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/aes runs/diffopt/joint_trial --device cuda --joint-buffers
```

也可用 DIFF_AES_METHOD=joint 和 DIFF_DEVICE=cuda 呼叫 run.sh。直接使用 CLI 時，--joint-buffers 與先前的 --repair-hold 互斥。每個 D 腳有一組三項 softmax，初始 logits 為 [4, 0, 0]，依序代表不插入、BUFx2 RVT、BUFx3 RVT。Adam 同時更新這些參數和原有的 sizing、VT 參數。每五步及最後一步以 argmax 投影，最佳離散組合再執行 slew 修復。

論文第 3.3 節使用單一 buffer 型號並調整位置。這裡將式 (14)、(16) 至 (18) 改用兩種尺寸，且僅支援暫存器 D 腳前的末端分支。上游 SPEF 以機率加權的輸入電容計算負載和 Elmore 延遲。插入時用 Liberty 查表求延遲與輸出 slew，輸出短線假設 0.3 fF、忽略電阻。三種狀態的到達時間與 slew 依機率混合後才計算 setup 和 hold。損失另計預期漏電、每顆 BUFx2 和 BUFx3 分別 0.000030 和 0.000036 的插入成本，以及隨訓練進度提高的離散化懲罰。這些係數是本次實驗設定。

實際位置在離散化後依各型號寬度分配鄰近空位，未做連續位置最佳化或內部 Steiner 分支插入。adam.json 的 buffer_choices 是模型選擇，placements 是實際放置清單。若空位不足，未放入的候選仍會出現在模型預測中。請以重繞後的 summary.csv 確認結果。

joint1 在 GTX 1650 Ti 執行 40 步，建模 25.12 秒，最佳化與寫檔 33.19 秒，PyTorch 顯存尖峰 310.89 MiB。562 個候選點中放入 116 顆 BUFx2 和 23 顆 BUFx3。官方重繞後 BC、TC、WC setup TNS 為 −21.443、−28.553、−41.425 ns，hold 扣分為零，slew 和電容違規均為零。TC 和 WC 的 setup WNS 比 adam5 分別退步約 2.93 和 5.33 ps。排除 runtime 的暫估分數由 0.64355 提升至 0.66169。報告位於 runs/diffopt/joint1_eval/summary.csv 與 runs/diffopt/joint1_score_no_runtime.json。

### 連續 buffer 位置

```bash
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/aes runs/diffopt/position_trial --device cuda --position
```

使用 run.sh 時可設定 DIFF_AES_METHOD=position 和 DIFF_DEVICE=cuda。--position 已包含聯合 buffer 訓練。position.py 實作論文式 (12)，每個軸以 sigmoid 把參數映射至 0 到 1，從線段中點出發，中心座標限制在原始驅動腳和 D 腳的矩形內。位置、插入機率、buffer 尺寸、原有 cell 的尺寸與 VT 共用 Adam 更新。最佳離散 checkpoint 會保存同一步的連續座標。

AES 有 528 個單一接收端候選點，其餘 34 個共用分支沿用 joint 模型。腳位座標依原始 cell 和 LEF 腳位外框中心估算，沒有隨驅動器換型重算。依 buffer 的 A、Y 腳偏移計算前後段曼哈頓距離，以原始距離為分母，分母下限 270 DBU。對每個 corner，分段電容、電阻依距離比例縮放，純線路 Elmore 延遲依比例平方縮放。上游以機率加權負載和延遲傳播。這是重繞前的估算，未建模新增 via 或繞道。

adam.json 的 target_centers_dbu 是合法化前中心，placements 的 x、y 是實際左下角，單位為 DBU（1000 DBU = 1 µm）。合法化在原有 cell 尺寸決定後，依各 buffer 寬度尋找最近的可用空位，可能超出原矩形。沒有移動原有 cell。

pos1 在 GTX 1650 Ti 上完成 40 步 Adam，建模 24.43 秒，最佳化與輸出 35.89 秒，PyTorch 顯存尖峰 311.28 MiB。137 顆 buffer（115 顆 BUFx2、22 顆 BUFx3）均有目標座標且已放置，合法化前後中心的曼哈頓距離中位數為 0.303 µm。官方 evaluator 通過合法性和等價性檢查。相較 joint1，BC、TC、WC 的 setup WNS 各改善 0.62、1.05、1.80 ps，setup TNS 各退步 0.025、0.011、0.026 ns。Hold 扣分、slew 和電容違規數均為零。排除 runtime 的暫估分數由 0.661695 升至 0.664743。詳見 runs/diffopt/pos1_eval/summary.csv 和 runs/diffopt/pos1_score_no_runtime.json。

### 同列移動與混合密度懲罰

```bash
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/aes runs/diffopt/move_trial --device cuda --move
```

run.sh 可使用 DIFF_AES_METHOD=move 和 DIFF_DEVICE=cuda。此模式包含 --position 的功能，保留原先的固定位置模式供對照。AES 的 14,430 顆可調邏輯閘中，有 5,610 顆因解除右側空位限制而取得更多選項，候選總數由 72,105 增為 147,918。

- movement.py 使用 32 × 32 個 bin，以二次 B-spline 分配 cell 和 buffer 的期望面積。對位置以鏡射邊界和 FFT 求靜電能梯度，對尺寸與 buffer 選擇只懲罰超過 75% 的 bin 密度。另外加入相鄰重疊與位移成本。這是依論文第 3.4 節實作的同列版本。
- GPU Adam 對可調 cell 的水平位移使用 ±4 個 site 的平滑界限。單一接收端邏輯線以 cell 中心距離變化估計 SPEF RC，暫存器末端分支沿用腳位模型並更新驅動端位置。多接收端仍用固定 SPEF。離散 checkpoint 採時序、電氣限制和漏電等原有目標選擇，未把合法化後的實際位移扣分加入選擇。
- 固定物件和不可調 cell 將各列分成 1,088 個區段。超出容量時優先保護原始 slew 超過 315 ps 的驅動器，對其餘放大決策按增寬量從大到小處理，盡量保留同 VT 且符合剩餘空間的最大尺寸，無此選項才恢復原型號。接著以有界等序迴歸對齊 54 DBU 的 site，保留 cell 順序和原列。合法化位移可超過訓練時的 ±4 個 site。最後才依更新後的空位配置 buffer。沒有跨列移動或重排。
- adam.json 的 movement 記錄原空位不足的放大請求、保留數、因容量而縮小的決策數（reverted）和移動數。moved_x_dbu 是實際新座標。history 記錄合法化前的結果。最終時序請查重繞後的 summary.csv。

#### 同列移動重繞結果

move3 在 GTX 1650 Ti 上完成 40 步 Adam。建模 30.78 秒，最佳化與寫檔 48.87 秒，PyTorch 顯存使用尖峰 415.06 MiB。共 831 顆移動，153 顆新增 buffer。367 顆要求超過原空位的寬度，合法化後 364 顆仍超過原空位，其中 257 顆原先右側空隙為零。全部邏輯元件平均位移 0.00602 µm，最大位移 1.188 µm。

| 版本 | BC setup TNS (ns) | TC setup TNS (ns) | WC setup TNS (ns) | WC slew 違規 | 排除 runtime 暫估分數 |
|---|---:|---:|---:|---:|---:|
| pos1，原有 cell 固定 | −21.467 | −28.564 | −41.451 | 0 | 0.66474 |
| move2，超量時恢復原型號 | −18.834 | −26.131 | −38.007 | 34 | 0.69855 |
| move3，優先保護高 slew 驅動器並保留可容納尺寸 | −17.970 | −25.310 | −37.575 | 0 | 0.75628 |

move3 通過合法性與等價性驗證。三個 corner 仍有負 hold slack，但均在計分容忍範圍內。面積由 pos1 的 1712.79 增至 1731.48 µm²，三個 corner 的動態功耗與漏電均增加。排除 runtime 後，A2 為 0.76585。實驗紀錄見 runs/diffopt/move3/adam.json、runs/diffopt/move3_eval/summary.csv 和 runs/diffopt/move3_score_no_runtime.json。

### 二維移動和相鄰列合法化

```bash
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/aes runs/diffopt/xy_trial --device cuda --move-2d
```

使用 run.sh 時設定 DIFF_AES_METHOD=move2d 和 DIFF_DEVICE=cuda。原有 --move 仍只做水平移動。

- GPU Adam 同時更新可調 cell 的 X、Y 位置、尺寸、VT 和 buffer 參數。水平位移限制在 ±4 個 site，垂直位移限制在 ±1 列（270 DBU）。兩軸均回傳單一接收端 RC、末端 buffer 和密度梯度。多接收端網路維持原 SPEF。訓練過程使用 cell 中心估計距離，不預測換列翻轉後的精確腳位或繞線。
- 合法化先依原列固定障礙物劃分區段，包括空區段。依擁擠程度和垂直移動意願逐一試排相鄰列，只有目標區段寬度足夠、兩區段合計成本降低時才轉移。成本考量區段超量、對原點及訓練目標的曼哈頓距離。每個 cell 至多跨一列。若仍超量才縮小尺寸。最後對齊 site，依 AES 的列方向切換 N 和 FS，再分配 buffer 空位。
- adam.json 的 movement.crossed 是跨列數，包含於 movement.moved。changed_rows 記錄跨列元件的新 X、Y（DBU）和朝向。moved_x_dbu 包含所有移動元件的最終 X。若要比較同一次訓練中因合法化縮小的數量，請查看 movement.reverted。

xy1 在 GTX 1650 Ti 執行 40 步，建模 27.14 秒，最佳化與輸出 50.75 秒，顯存尖峰 418.58 MiB。821 顆移動，18 顆上移、15 顆下移。以本輪尺寸計算，原列有 9 個區段合計缺 44 個 site。跨列後保留了全部 359 顆超出原始空位的放大決策，含 257 顆原先右側零空隙的 cell。合法性、等價性和 21 項單元測試均通過。

| 版本 | BC / TC / WC setup TNS (ns) | 平均位移 (µm) | PPA 分項 | 排除 runtime 暫估分數 |
|---|---|---:|---:|---:|
| move3 同列 | −17.970 / −25.310 / −37.575 | 0.006022 | 0.714488 | 0.756280 |
| xy1 跨列 | −17.589 / −25.242 / −37.582 | 0.005798 | 0.713735 | 0.757072 |

兩版分別訓練，選出的尺寸和 buffer 也有差異。跨列版的位移項改善抵消了 PPA 分項小幅下降。TC 和 WC setup WNS 分別退步 3.88 ps 和 6.04 ps。詳見 runs/diffopt/xy1/adam.json、runs/diffopt/xy1_eval/summary.csv 和 runs/diffopt/xy1_score_no_runtime.json。

### AES Steiner Tree Buffering

```bash
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/aes runs/diffopt/tree_trial --device cuda --steiner
bash evaluator/eval.sh aes runs/diffopt/tree_trial_eval \
    --def runs/diffopt/tree_trial/aes.def --verilog runs/diffopt/tree_trial/aes.v
```

run.sh 使用 DIFF_AES_METHOD=steiner 和 DIFF_DEVICE=cuda。--steiner 包含二維移動、相鄰列合法化和 buffer 位置訓練。--move-2d 仍保留舊的暫存器末端插入模型。

**拓撲與位置**　steiner.py 以 AES 原始 DEF 的 I/O 座標、OpenDB 匯出及 LEF 腳位中心建立資料網路的近似直角 Steiner tree。對每組接收端取距上游最近的包圍盒內 Hanan 點，沿跨度較大的一軸以中位數分割，遞迴建立子樹。零長度的內部分岔合併，重合的接收端仍保留各自的 pin cap。每個分岔點的 X、Y 各自取自原始端點，因此可把梯度傳回提供該軸座標的 cell。拓撲和座標來源在一次訓練中固定，不保證最短樹。時鐘網路和無接收端的輸出不參與。

**時序傳播**　式 (12) 決定各分支上的連續插入位置。每個 corner 的 SPEF 線電容依原始樹總長分配，線電阻以全部根到接收端的 SPEF 路徑電阻總和校準。總長不足 270 DBU 的網路補入固定接入長度，確保不移動、不插入時的總負載與原 SPEF 相同。依式 (13) 至 (15) 由葉至根計算期望負載。插入時上游只看到前段線電容和 buffer 輸入電容，buffer 驅動後段和下游子樹。再按邏輯層和分支深度由根至葉傳播 Elmore 延遲、Liberty 延遲、slew 和到達時間。GPU Adam 同時更新插入機率、分支相對位置、cell 尺寸、VT 與二維座標。

**實作差異與限制**　原文使用固定型號，本版延續 BUFx2 RVT、BUFx3 RVT 和不插入的三項 softmax。暫存器 D 腳的初始 bypass logit 為 4，其他分支為 9，抑制大量低機率插入對深層路徑的擾動。使用分段線性插值查表。重建樹的寄生分配和實際繞線不同，驅動器的原始負載吻合不代表每條路徑延遲吻合。模型未直接處罰新增 buffer 自身的輸出負載違規，應以重繞後的實測為準。

**輸出**　adam.json 的 buffer_choices 和 target_centers_dbu 使用分支編號。placements 記錄實際放置的分支編號、座標及方向。若找不到位置，該分支跳過插入，下游連回最近的已放置上游 buffer 或原驅動器。DEF、Verilog 同步更新，新增實例與線名分別為 diff_buf_編號 和 diff_branch_編號。輸出埠保留原線名，新增線在輸出 buffer 的輸入側。

#### AES 重繞實驗 tree2

GTX 1650 Ti 執行 40 步。15,568 條資料網路共 50,011 個候選點，其中 14,288 個為內部分岔點。建模 31.43 秒，最佳化與輸出 152.23 秒，PyTorch 顯存尖峰 530.59 MiB。實際放置 537 顆 BUFx2 和 276 顆 BUFx3。由最終 DEF 追蹤，600 顆驅動多個接收端，138 顆僅驅動一個一般邏輯輸入，75 顆僅驅動一個暫存器輸入，最長串接 4 級。

| 版本 | BC / TC / WC setup TNS (ns) | 面積 (µm²) | 排除 runtime 的暫估分數 |
|---|---|---:|---:|
| xy1 暫存器末端 | −17.589 / −25.242 / −37.582 | 1732.10 | 0.75707 |
| tree2 分支插入 | −12.771 / −19.178 / −29.511 | 1784.27 | 1.02244 |

tree2 通過官方合法性及等價性檢查。三個 corner 均無 slew、電容、fanout 違規及全域繞線溢位。仍有 hold 負 slack，均在計分容忍範圍內。相較 xy1，面積、動態功耗和漏電上升。模型預測的 WC setup TNS 為 −24.37 ns，較重繞結果樂觀約 5.14 ns。官方計時尚未取得。紀錄位於 runs/diffopt/tree2/adam.json、runs/diffopt/tree2_eval/summary.csv 及 runs/diffopt/tree2_score_no_runtime.json。

### CUDA 分支加速和完整計時

使用 --steiner 時，--branch-backend auto 會在支援 Triton 的 NVIDIA CUDA 環境（compute capability 至少 7.0）選用融合核心。--branch-backend torch 可強制使用原有的 PyTorch 實作，--branch-backend triton 要求融合核心。若驅動程式或編譯器不相容，請檢查 TRITON_PTXAS_PATH。此版本預設優先使用 PyTorch 隨附的 ptxas，已有環境設定則沿用。實測使用 PyTorch 2.6.0+cu118、Triton 3.2 和 GTX 1650 Ti。

branch_cuda.py 在每個樹深度以一個核心計算前向時序，反向則由葉到根重算局部導數，累加共用上游的梯度。線路延遲、兩種 buffer 的輸出負載與插入機率先依運算順序排列。融合核心保留 float64 和原查表的雙線性插值與區間外推。這條路徑適用目前的兩種 buffer、rise/fall 分析和一階梯度。

以下命令比較同一張 GPU 上的兩種實作。每輪包含 BC、TC、WC 的 setup 和 hold 前後向傳播。先暖機，交替測試順序，每次同步 GPU。測量排除首次編譯、建模、重繞和輸出，逐一檢查所有 endpoint slack 與四組梯度。

```bash
runs/diffopt/cu118/bin/python -m diffopt.benchmark_tree runs/diffopt/aes \
    --output runs/diffopt/my_tree_benchmark.json
```

在此 WSL2 主機可從 repo 根目錄執行以下命令。需有本機 udxs/ispd27:v2、runs/diffopt/cu118 虛擬環境、可用的 /dev/dxg 與 /usr/lib/wsl。使用尚未存在的執行名稱。

```bash
bash diffopt/wsl_timed.sh steiner_timed
```

容器以目前使用者執行，停用網路，唯讀掛載 repo、WSL 驅動和虛擬環境所需的主機 Python 目錄，只有 runs/diffopt 子目錄掛載為可寫。DIFF_PYTHON 指定工具的 Python，evaluator 繼續使用容器內的 Python。run_submission.py 從 OpenROAD 匯出開始計時，包含重新建模、Triton 首次編譯、40 步 Adam、合法化及寫檔。flow_s 還包含設計驗證和重繞。score.py 使用相同流程產生的 runtimes.json，驗證憑證，不使用 --allow-unverified。

#### fast1 實測

使用本機 GTX 1650 Ti 在競賽容器中執行 AES 40 步，通過設計和計時驗證。run_submission.py 量到工具 106.65 秒，包含評估的完整流程 207.00 秒。runtime 扣分 0.004478，含時間的 provisional score 為 1.017958。完整紀錄見 runs/diffopt/fast1/evaluation/score.json 與 runtime_validation.json。

| 測量範圍 | 原版 | 融合核心 | 加速 |
|---|---:|---:|---:|
| 六組時序前向與反向，暖機後三輪中位數 | 2.670 s | 0.942 s | 2.83× |
| 40 步最佳化與寫檔，單次實驗 | 152.23 s | 54.55 s | 2.79× |

第一列來自 runs/diffopt/fast1_bench.json，在同一主機環境交叉量測，最大 slack 差 3.41e−13 ps，四組梯度的最大絕對差為 2.36e−12。第二列比較主機 tree2 與容器 fast1 的內部計時，未量測 tree2 的完整流程。PyTorch 顯存尖峰由 530.59 MiB 降至 486.43 MiB。兩次產生的 AES DEF 與 Verilog 各自 SHA-256 相符，重繞後的三個 corner 時序相同。

### JPEG 單時鐘 GPU 實驗

在 WSL2 環境用第二個參數指定設計，省略時預設為 AES。每次請使用新的執行名稱。

```bash
bash diffopt/wsl_timed.sh jpeg_trial jpeg
```

JPEG 採用 `--steiner`。只需重跑最佳化時，可沿用同一設計先前匯出的 OpenROAD 資料。直接重跑不產生計時憑證。

```bash
bash diffopt/extract.sh jpeg runs/diffopt/jpeg_clk
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/jpeg_clk runs/diffopt/jpeg_out \
    --design jpeg --device cuda --steiner
DIFF_JPEG_EXPORT=runs/diffopt/jpeg_clk runs/diffopt/cu118/bin/python -m unittest diffopt.test_diffopt.JpegTiming
```

JPEG 有 4,390 個暫存器。為控制顯存，使用單組到達時間，保留各暫存器的時鐘到達時間及 slew。I/O setup 以 20% 週期及時鐘延遲中位數估算，排除 I/O hold。每個角落取原始設計 OpenSTA 同一端點各路徑群組的最差 slack，加入固定修正量。候選 slack 等於原始 OpenSTA slack 加上可微分模型預測的變化量。路徑切換後的共用時鐘路徑修正和 I/O 預算仍有誤差。起始值符合 OpenSTA 是校準結果，預測能力要用新設計重繞後的數據檢驗。

68 個 TIE 輸出保留實體接線及負載，排除於 sizing 及有效時序起點。非同步控制腳保留電氣負載，未建立 recovery/removal 梯度。校準會檢查 4,416 個 setup 端點及 4,390 個 hold 端點，並拒絕匯出資料中未納入模型的負 slack。JPEG 未逐一匯出資料腳位 slew，使用模型估算，其電氣違規以重繞結果為準。掃描模式、多時鐘與含 SRAM 的設計尚未支援。

#### jpeg_gpu1 實測

GTX 1650 Ti、CUDA、Triton、40 步。官方等價、合法性、重繞和計時驗證通過，暫定分數 1.178758。PyTorch 顯存配置尖峰 2,151.74 MiB。建模 83.57 秒，最佳化與寫檔 85.93 秒，含匯出的工具時間 215.70 秒，完整流程 439.28 秒。測量期間有部分試跑及低優先權回歸測試重疊，耗時僅供參考。

| 角落 | 原始 setup TNS (ns) | 模型預測 (ns) | 重繞 setup TNS (ns) | 違規量減少 | 重繞 hold TNS (ns) |
|---|---:|---:|---:|---:|---:|
| BC | −192.268 | −44.525 | −48.374 | 74.84% | −1.580 |
| TC | −268.377 | −48.449 | −52.124 | 80.58% | 0 |
| WC | −442.684 | −82.633 | −92.797 | 79.04% | 0 |

模型預測取自合法化前的第 40 步。重繞後所有角落的 setup TNS 都比預測更差，WC 差約 10.16 ns。BC hold TNS 從 −5.162 ns 改善到 −1.580 ns，仍落後參考 resizer 的 −0.024 ns，hold 扣分 0.193319。所有角落的 slew、cap、fanout 違規與 global routing overflow 皆為 0。

官方確認 13,198 個 master 替換、698 個新 buffer，移動 3,695 個元件。合法化紀錄包含 202 個跨列移動，原地空間不足的擴大需求從 1,307 個保留 1,303 個。完整資料位於 `runs/diffopt/jpeg_gpu1/evaluation/` 的 `summary.csv`、`score.json`、`runtime_validation.json`，最佳化過程在 `runs/diffopt/jpeg_gpu1/tool.log`。

### 切換單組 arrival 和 CRPR

`diffopt.aes_adam` 支援 `--sta-mode auto|compact|crpr`。預設 auto 保留 AES 的 crpr 與 JPEG 的 compact。JPEG 匯出只收集暫存器時鐘腳位的到達時間，缺少 CRPR 所需的時鐘 buffer 資料，因此不接受 crpr。

```bash
bash diffopt/wsl_timed.sh aes_compact_trial aes compact
bash diffopt/wsl_timed.sh aes_crpr_trial aes crpr
```

直接透過 `diffopt/run.sh` 執行 Adam 時可設定 `DIFF_STA_MODE=compact`。VT 單次試驗使用原有 CRPR。單獨重跑最佳化可用下列命令。

```bash
runs/diffopt/cu118/bin/python -m diffopt.aes_adam runs/diffopt/aes runs/diffopt/aes_compact_out \
    --design aes --steiner --device cuda --sta-mode compact
```

compact 在每條 net 只傳播一組 rise/fall arrival，不建立暫存器兩兩配對矩陣，也不為每個 capture clock class 複製 timing arc 的中間值。使用 Python API 時，請在設定好寄生參數、裝置和 Steiner 樹後呼叫 `model.calibrate_endpoints()`，CLI 會自動執行。固定修正取自原始 OpenSTA 端點 slack 和同一條件下模型估計值的差。這是本專案為 ISPD 2027 加入的近似，論文沒有交代其 CRPR 做法。AES 的虛擬 I/O 時鐘、輸出埠 hold、資料 slew 校準都保留。若關鍵路徑切換，固定修正可能產生誤差。

#### AES 40 步 GPU 比較

同一張 GTX 1650 Ti、FP64、Triton，兩次獨立執行，各自選出第 40 步。皆通過等價、合法性和正式計時驗證。compact 的評估階段與低優先權回歸測試部分重疊，完整流程時間受主機負載影響。

| 量測 | fast1 (crpr) | aes_compact1 (compact) |
|---|---:|---:|
| PyTorch 顯存配置尖峰 MiB | 486.43 | 425.14 |
| 最佳化與寫檔 s | 54.55 | 47.57 |
| 工具時間 s | 106.65 | 104.39 |
| 完整流程 s | 207.00 | 213.26 |
| 重繞 setup TNS，BC / TC / WC，ns | −12.771 / −19.178 / −29.511 | −12.422 / −19.068 / −29.577 |
| 重繞 hold TNS，BC / TC / WC，ns | −0.426 / −0.159 / −0.065 | −0.466 / −0.168 / −0.074 |
| 暫定分數 | 1.017958 | 1.052917 |

比較各自 adam.json 的最後一次預測和 evaluation/summary.csv 的實測，三個角落 setup TNS 平均絕對誤差為 4.036 和 1.172 ns。兩次最佳化輸出不同，compact 另有端點校準，因此這組數據只能比較兩條流程，不能單獨衡量 CRPR 的精度或推估大型電路節省比例。

### FP32 與融合 Liberty 查表

Adam CLI 預設 `--precision fp64`，`--precision fp32` 將浮點模型、位置、機率和 Adam 變數切為單精度。索引仍是 int64，OpenROAD 使用原設定。另可選 `--fused-lut` 在 CUDA Steiner 流程用 Triton 做 cell LUT 雙線性插值。前向直接讀共享表格，反向用原來的 slew 和 load 重算局部斜率，避免為每個候選保留多份索引和插值中間量。僅支援對輸入的一階梯度，表格為常數。兩個選項可以分開測量。

```bash
bash diffopt/wsl_timed.sh aes_single aes compact fp32
DIFF_FUSED_LUT=1 bash diffopt/wsl_timed.sh aes_single_fused aes compact fp32
runs/diffopt/cu118/bin/python -m diffopt.benchmark_precision aes runs/diffopt/aes runs/diffopt/aes_compare.json --include-fused
runs/diffopt/cu118/bin/python -m diffopt.benchmark_precision jpeg runs/diffopt/jpeg_clk runs/diffopt/jpeg_compare.json --include-fused
```

benchmark_precision 固定種子，用同一批隨機擾動的 sizing、buffer logits 及兩組位置，每種設定在各自精度下校準原始端點。依序量測 FP64、FP32 及可選的 FP32 融合版，各暖機一次、重複三輪，每輪包含三角落的 setup、hold 前後向運算並同步 CUDA。梯度目標為受約束端點 slack 總和，JPEG 不含輸出埠 hold。顯存採 PyTorch 已配置的位元組數，常駐量於暖機後讀取，暫時量為尖峰扣除常駐量。此測試排除 Adam 更新、密度、合法化、寫檔、外部驅動與 CUDA 快取保留空間。

#### 核心測試結果

GTX 1650 Ti，compact，測試紀錄在 `runs/diffopt/aes_prec1.json` 和 `runs/diffopt/jpeg_prec2.json`。使用相同的 Triton Steiner 核心，融合版再加上 cell LUT 核心。單位為 MiB 和秒。

| 設計 | 模式 | 常駐 | 暫時 | 尖峰 | 三輪時間中位數 | 對 FP64 最大 slack 差 (ps) |
|---|---|---:|---:|---:|---:|---:|
| AES | FP64 | 167.75 | 225.61 | 393.36 | 1.168 | — |
| AES | FP32 | 141.42 | 118.37 | 259.78 | 1.394 | 0.000454 |
| AES | FP32 融合 | 141.42 | 76.74 | 218.16 | 1.089 | 0.000454 |
| JPEG | FP64 | 815.70 | 1,197.28 | 2,012.98 | 1.650 | — |
| JPEG | FP32 | 699.55 | 629.56 | 1,329.12 | 1.665 | 0.001152 |
| JPEG | FP32 融合 | 698.22 | 366.32 | 1,064.54 | 1.392 | 0.001152 |

四組梯度裡，融合版對 FP64 的相對 L2 誤差最大值為 AES 5.74e−6、JPEG 8.11e−4，均出現在元件位置。只測試一組固定擾動，誤差不代表迭代後離散解的差異。兩個設計分別減少 44.5% 和 47.1% 尖峰配置。JPEG 在融合後，常駐資料已占尖峰約 66%。計時與其他主機工作部分重疊，時間僅供參考。

#### AES 完整流程

三種設定均使用 compact、40 步 Adam 和 Triton Steiner。完整流程經競賽評估器檢查與重繞。

| 執行 | 精度 | 顯存尖峰 MiB | 最佳化與寫檔 s | 工具 s | 完整流程 s | 暫定分數 |
|---|---|---:|---:|---:|---:|---:|
| aes_compact1 | FP64 | 425.14 | 47.57 | 104.39 | 213.26 | 1.052917 |
| aes_fp32_1 | FP32 | 281.03 | 55.67 | 121.84 | 249.27 | 1.021407 |
| aes_fp32_lut1 | FP32 融合 | 239.49 | 54.96 | 123.16 | 229.47 | 1.026462 |

FP32 融合版顯存比 FP64 少 43.7%，三個角落重繞 setup TNS 分別為 −12.536、−19.185、−29.653 ns。每種只跑一次，與其他建模或測試部分重疊，未能證明完整流程有加速。aes_fp32_1 在官方驗證與評分完成後外層 shell 報錯，保留該次已驗證的分數和計時。更新後的 aes_fp32_lut1 完整命令退出碼為 0。FP64 保留為預設。

### Nyuzi 圖結構檢查

```bash
bash diffopt/extract.sh nyuzi runs/diffopt/nyuzi_graph
python3 -m diffopt.graph runs/diffopt/nyuzi_graph
```

在競賽容器讀取 Nyuzi 的十種 SRAM LEF 與 Liberty。圖建構時將同步讀寫的 SRAM 視為時序邊界，從各讀寫時鐘追蹤時鐘樹。實測 367,286 個元件、40,906 個暫存器、55 個 SRAM、41 個組合邏輯層級。原地尺寸篩選後有 285,938 個可調元件及共 2,011,212 個選項。這個入口只匯出結構，尚未執行繞線、SRAM 的 clock-to-Q、setup 與例外路徑建模，也尚未支援 Nyuzi 的 GPU 最佳化。不要把它當成可提交的解。
