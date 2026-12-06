# Phase 0：GR-aware 優化的原始碼筆記

版本：容器 `udxs/ispd27:v2` 內的 `/OpenROAD`（8443f6f）與 `/OpenROAD-flow-scripts`（a12d469）。
下面路徑都是容器內路徑，OpenROAD 的省略 `/OpenROAD/src/`。

## 1. `estimate_parasitics -placement` 和 `-global_routing` 的差別

| | `-placement` | `-global_routing` |
|---|---|---|
| 拓撲 | 每個 net 做一棵 Steiner tree（`est/src/EstimateParasitics.cpp:820` `estimateWireParasiticSteiner`） | 讀 grt 的 GRoute 線段（`est/src/MakeWireParasitics.cpp` `makeRouteParasitics`） |
| 線 RC | `set_wire_rc -signal/-clock` 的**單一** RC，依 H/V 長度比例混合（EstimateParasitics.cpp:860-875） | 每條線段套**所在層**的 `set_layer_rc`（MakeWireParasitics.cpp `layerRC`） |
| via | 只有 pin 到 Steiner 點的 via 電阻（`insertViaResistances`） | 每個層間 via 都加 `set_layer_rc -via` 電阻 |
| pin 連接 | Steiner 點直接接在 pin 位置 | pin 先拉一段線到 **GCell 中心**，再接上 route（`makeParasiticsToPin`），長度 = pin 到 GCell 中心的曼哈頓距離 |
| 繞線 | 無（最短 Steiner） | 包含 detour、避開壅塞、換層 |

ASAP7 的設定（`platform/asap7/util/setRC.tcl`）：wire signal C = 0.166，各層 C 介於 0.155 到 0.187（M2-M7）。所以**每單位長度的 C 兩邊差不多**。rccmp 量到短 net 的 GR/PL C 約 2 倍、長 net 約 1.08 倍，差距主要來自 GCell 中心的 pin stub、via 和 detour，而不是單位 RC。

nyuzi 的 `rc.tcl` 會依 scene 把 C 乘上 0.9 / 1 / 1.1，PL 和 GR 都吃這個設定。

## 2. rsz 怎麼用 parasitics

**sizing / VT swap / pin swap**：rsz 不直接讀 RC，只看 STA 算出的 delay 和 slack。所以 parasitics 來源只透過數值影響決策，演算法本身不分支。

**真正依來源分支的地方**（`rsz/src/Resizer.cc`）：

- `runRepairSetupPreamble`（約 :1745）、`repairDesign`（:5052）、`repairHold`（:5433）、`recoverPower`（:5500）：GR 模式下會先 `opendp_->initMacrosAndGrid()`。
- `replaceCell`（:3108）、`makeInstance`（:5987）、`insertBufferPostProcess`（:6005）：GR 模式下每次換 cell 或新增 cell 都會呼叫 `opendp_->legalCellPos`。它只負責拉回 core、避開 macro、對齊 site/row（`dpl/src/Place.cpp:1348`），**不處理重疊**，重疊仍要靠最後的 `detailed_placement`。
- `resizeToTargetSlew`（:2698）：GR 模式下 repair_design 可以用 `load_cap_hint` 跳過 `ensureWireParasitic`，省掉每插一個 buffer 就跑一次增量 FastRoute 的成本。

**setup repair 的結構**：`repair_timing -setup` 會進到 `Optimizer::run`（`rsz/src/Optimizer.cc:160`），phase 預設是 `LEGACY LAST_GASP`，legacy 類的 phase 後面會自動補一個 `CRIT_VT_SWAP`。baseline 用了 `-skip_last_gasp`，所以實際跑的是 LEGACY + CRIT_VT_SWAP。整段包在一個 `IncrementalParasiticsGuard` 裡（Optimizer.cc:173）。

## 3. 增量 GR / parasitics 更新

1. **guard 會自動建立增量 GR**：`IncrementalParasiticsGuard` 的建構子（EstimateParasitics.cpp:1514-1545）發現來源是 GR 時，會 new 一個 `grt::IncrementalGRoute`，它會註冊 grt 的 ODB callback。所以 rsz 指令**不需要**自己包 `global_route -start/-end_incremental`。
2. **net 怎麼被標髒**：ODB callback 把 net 標成 `parasitics_invalid_`（est）和 `dirty_nets_`（grt）。
3. **更新流程**：`updateParasitics()`（EstimateParasitics.cpp:494）在 GR 模式下先跑 `incr_groute_->updateRoutes()`，也就是 `GlobalRouter::updateDirtyRoutesFastRoute`；再對每個 invalid net 跑 `estimateGlobalRouteRC(net)`；最後 `delaysInvalidFromFanin`。
4. **不是每個髒 net 都會重繞**（`grt/src/GlobalRouter.cpp:1140` `updateDirtyNets`）：只有 res-aware net，或 **pin 換了 GCell** 的 net 才重繞。純 resize 或 VT swap 時，pin 通常還在同一個 GCell，route 保留不動，只重算 RC（pin stub 長度可能有變）。
5. **guard 的前提**：建立時如果已經有 `parasitics_invalid_` 會報 EST-0104。這就是之前碰到「增量 GR 之後要先 `-placement` 再 `-global_routing`」的原因：只有 `estimateWireParasitics` 會清掉這個集合（EstimateParasitics.cpp:720）。
6. **為什麼 DPL 要另外包**：`detailed_placement` 不走 est 的 guard，所以 ORFS 用 `global_route -start_incremental` / `-end_incremental` 把它包起來，只重繞 DPL 動到的 net。

## 4. buffer 插入有沒有用 GR 拓撲

**setup 的 "buffer" move**：`BufferCandidate::apply` → `Rebuffer::rebufferPin`（`rsz/src/Rebuffer.cc:2405`）→ `makeBufferedNet`（`rsz/src/BufferedNet.cc:496`）。

- **PL 模式**用 `makeBufferedNetSteiner`：線段的 layer 是 null，套單一 wire RC。
- **GR 模式**用 `makeBufferedNetGroute`（BufferedNet.cc:1066）：直接拿 GRoute 的線段建樹，每段帶有 layer，wire RC 用該層的 `layerRC`（BufferedNet.cc:437、Rebuffer.cc:625）。via 電阻也算進去。
- **GR 模式不准重排拓撲**：`allow_topology_rewrite` 只在 PL 模式開（Rebuffer.cc:2450）。也就是說 GR 下只能沿著既有 route 插 buffer，不能重組分支。
- **插完以後**：新的 net 會被標髒，再由增量 FastRoute 重繞。所以 GR 拓撲只用來「決定在哪裡插、插幾個」，插完之後的實際繞線是重新產生的。

**repair_design**：同樣走 `makeBufferedNet`（`rsz/src/RepairDesign.cc:1172`），GR 模式下沿 GR 拓撲修 slew / cap / wire length。`-reroute` 旗標（預設關）會先嘗試 res-aware 重繞來代替插 buffer。

**repair_hold**：buffer 放在 driver 和 load 的中點（`rsz/src/RepairHold.cc:650`），不看拓撲。GR 模式只多了 `legalCellPos`，以及用 GR RC 評估。

## 5. `reroute` move：對本競賽無效

- `RerouteGenerator`（`rsz/src/move/RerouteGenerator.cc:33`）和 `tryRerouteNet`（Resizer.cc:5073）只在 GR 模式下生效。做法是把 net 設成 res-aware（`setNetIsResAware`），讓 FastRoute 把它繞到電阻較低的高層金屬。
- 這個旗標只存在 grt 的記憶體裡（`grt/src/GlobalRouter.cpp:1110`），**不會寫進 ODB 或 DEF**。evaluator 讀的是我們輸出的 DEF/Verilog，再從頭跑一次 `global_route`（`evaluator/internal/evaluation.tcl:255-260`），所以 reroute 的效果會完全消失。更糟的是，工具內的 timing 會因此變得過度樂觀。
- **結論**：Flow B/C 的 move sequence 不要用 `reroute`。原計畫的 C-lite（`vt_swap reroute`）改成只用 `vt_swap`，或者直接取消。

## 6. ORFS 的做法

ORFS 本身就是一個 Flow C 的結構：

- **CTS 階段**（`flow/scripts/cts.tcl:39-82`）：`estimate_parasitics -placement` → `repair_timing` → `detailed_placement`。
- **GRT 階段**（`flow/scripts/global_route.tcl`）：
  ```
  global_route
  estimate_parasitics -global_routing
  repair_design
  global_route -start_incremental; detailed_placement; global_route -end_incremental
  estimate_parasitics -global_routing
  repair_timing                      （沒給 -setup/-hold，所以兩者都修）
  global_route -start_incremental; detailed_placement; global_route -end_incremental
  estimate_parasitics -global_routing
  repair_timing -setup -sequence "vt_swap reroute" -repair_tns 0 -skip_last_gasp
                                     （OPT_POST_GRT_WNS=1，預設）
  ```
  `SKIP_INCREMENTAL_REPAIR` 預設 0，`RECOVER_POWER` 預設 0。`OPT_POST_GRT_WNS=1` 時不跑 recover_power。

## 7. 對實驗的影響與預測

- **工具內 GR 和 evaluator 的 GR 不會完全一樣**：evaluator 是對最終 DEF 從頭跑 GR，工具內是歷經多次增量更新的 route。兩者差多少要實測，做法是比較工具最後一次 `estimate_parasitics -global_routing` 的 WNS/TNS 和 evaluator 的 `summary.csv`。
- **GR 參數必須和 evaluator 一致**：`set_routing_layers -signal M2-M7 -clock M4-M7`、`set_global_routing_layer_adjustment * 0.25`、`set_global_routing_random -seed 42`、`global_route -allow_congestion -congestion_iterations 30`。
- **runtime**：GR 模式下每次 move 後的 `updateParasitics` 都會跑增量 FastRoute，而且 `legalCellPos` 也有成本，預期 repair_timing 會比 PL 模式慢。runtime penalty 是線性的，必須和分數一起看。
- **預測**（根據 rccmp 的結論）：
  - setup 排名在 PL 和 GR 下幾乎相同，所以 B/C 在 setup 上的提升應該不大。
  - hold 和 slew/ERC 在 PL 下嚴重低估（aes WC slew：PL 231 ps vs GR 1565 ps），預期 GR 版本的 repair_design 和 hold repair 收益最大。
  - Flow C 的第二輪 repair_design 預期是主要得分來源。

## 8. 實作時碰到的細節（Phase 1）

- **GCELLGRID**：`global_route` 會在 block 裡建立 GCell grid，`write_def` 會把它寫成 `GCELLGRID` 行。輸入 DEF 沒有這幾行，而 legality 只在 `--post-route` 檢查時才忽略它，所以提交的 DEF 帶著它會被判定為「Fixed DEF data changed: GCELLGRID」並拒收。`load.tcl` 的 `write_outputs` 會在寫完 DEF 後把這幾行濾掉。
- **工具內 GR 能精確重現 evaluator**：GR 參數對齊之後，Flow B 在任何修改之前印出的 `GR_initial` timing 和 `reference_results/aes/baseline.csv`（R0）完全相同。例如 BC：setup WNS −198.65 ps、TNS −32351.96 ps，hold WNS −18.57 ps、TNS −1379.75 ps。
- **分數組成**：score = ppa − Σpenalty。penalty 有正負號，負值代表比 reference 好，會加分。所以「runtime penalty 歸零」的分數是 `score + runtime_penalty`。`summ.py` 已經照這個算。

## 9. 實驗結果（2026-12-06，全部合法，每個組合各跑一次）

A = `solution_baseline`（runs/sb-*），A′ = flowA2，其餘見 flow*.tcl。每格是總分，括號內是 runtime penalty 歸零的分數。

| | A | A′ | B | C | C-lite |
|---|---|---|---|---|---|
| aes | 0.598 (0.569) | **0.758 (0.766)** | 0.589 (0.569) | 0.715 (0.731) | 0.654 (0.642) |
| jpeg | 0.798 (0.773) | 1.014 (1.016) | 0.816 (0.810) | 0.994 (1.011) | **1.168 (1.272)** |
| aes/scan | −0.256 (−0.258) | 0.664 (0.727) | −0.322 (−0.305) | **0.665 (0.735)** | −0.236 (−0.210) |
| jpeg/scan | 0.710 (0.695) | 1.019 (1.050) | 0.682 (0.694) | 1.039 (1.077) | **1.073 (1.171)** |

tool runtime（s）：

| | A | A′ | B | C | C-lite |
|---|---|---|---|---|---|
| aes | 63 | 110 | 75 | 120 | 84 |
| jpeg | 110 | 170 | 151 | 202 | 386 |
| aes/scan | 160 | 292 | 197 | 308 | 216 |
| jpeg/scan | 335 | 558 | 463 | 595 | 912 |

### 觀察

- **C − A′（第二輪改用 GR RC 的淨效果）**：runtime 歸零後分別是 −0.035 / −0.005 / +0.008 / +0.027。有正有負，而且都很小，看不出 GR RC 帶來穩定的好處。
- **B − A（從頭就用 GR RC）**：0.000 / +0.037 / −0.047 / −0.001，同樣看不出穩定的好處。
- **C 和 A′ 遠勝 A 的原因是多跑了一輪**：
  - setup：第二輪 repair_timing 繼續改善 PPA。
  - scan 的 hold：第一輪 `repair_timing -hold` 停下來時 TNS 還在下降（aes/scan 從 −5601 降到 −3927 ps），看起來是撞到迭代上限。第二輪把 `*_test` scene 的 hold 修乾淨，hold penalty 從 0.86（aes/scan）和 0.18（jpeg/scan）降到 0。
- **displacement**：每多一次 DPL 都會增加位移。A′ 和 C 的 displacement penalty 在 0.02 到 0.06 之間，B 很小。
- **工具內的 GR timing 很準**：B 和 C 最後的 GR WNS 和 evaluator 差 0 到 7 ps；A′ 用 PL 看到的 WNS 比 evaluator 樂觀 25 到 55 ps。
- **C-lite（A 之後在 GR RC 上只做 VT swap，`-repair_tns 0`）**：
  - jpeg 和 jpeg/scan 的 PPA 大幅上升（0.74 → 1.24 和 1.21），而且完全不增加位移。
  - 但 runtime 很長（jpeg 386 s、jpeg/scan 912 s）。
  - aes 只多了 +0.07。
  - **還缺 A+VT(PL) 對照組**（A 之後在 PL RC 上做同樣的 VT-swap-only pass），所以目前無法把這個進步歸功於 GR。
