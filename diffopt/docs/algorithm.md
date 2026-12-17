# 從機率到合法電路

以下對應 `--steiner` 的 40 步實驗。中間時間單位為 ps，電容為 fF，位置用 DEF DBU。最終評估的 WNS 與 TNS 換為 ns。

## Gate 與 STA

同一個元件的候選集合為 $C_g$，原始 master 排在第一位。每組 logit 經過穩定 softmax，候選的 pin cap、delay、slew 和 leakage 以機率加權。

$$
p_{gi}=\frac{\exp(u_{gi})}{\sum_{j\in C_g}\exp(u_{gj})},\qquad
\bar a_g=\sum_{i\in C_g}p_{gi}a_{gi}
$$

[Level.evaluate](../propagate.py) 先以輸入 slew 和負載查各個候選的 Liberty 表，在候選內對條件取早或晚極值，再依機率求期望。沿電路層級傳遞 rise/fall。訓練以平滑極值合併競爭 arc，檢查點用硬極值。對晚到時間採用下式，早到時間用 $-LSE_\tau(-x)$。

$$
LSE_\tau(x)=m+\tau\log\sum_i\exp((x_i-m)/\tau),\qquad m=\max_i x_i
$$

[Clocks 與端點](../aes.py) 有兩條路徑。AES 的 crpr 依 launch/capture 共用時鐘 buffer 的早晚差分組。compact 傳一對 rise/fall，以原始電路的修正量固定校準端點。若 $x_0$ 是原設計，則

$$
s_e(x)=s_e^{OpenSTA}(x_0)+s_e^{model}(x)-s_e^{model}(x_0)
$$

關鍵路徑轉換時，固定修正可能失準。AES 每個角落的 setup 和 hold 各有 691 個端點。JPEG 的 setup 有 4,416 個端點、hold 有 4,390 個，輸出 hold 無約束。非同步控制腳計入負載，未建立 recovery/removal 梯度。

## 緩衝與移動

1. [Steiner 分支](../steiner.py) 依端點跨度與中位數遞迴分群，選 Hanan grid 上的分岔點。拓撲固定，座標跟隨對應腳位。
2. 每條邊的三個機率代表略過、BUFx2、BUFx3。兩個位置變數以 sigmoid 映射到上下游座標之間。從葉往根算負載，略過時傳下游電容，插入時只傳上游線段電容與 buffer 輸入電容。由根向葉混合兩類路徑的延遲和 slew。
3. [密度與位置](../movement.py) 把期望面積分配到 32 × 32 網格。對超過門檻的密度取平方懲罰並固定座標。求電場能量時固定面積，讓位置接收梯度。再納入原列鄰居重疊成本與平滑位移成本。

## 更新與離散化

[Objective.backward](../aes_adam.py) 各自建立六組時序圖，逐一反傳，最後只對 softmax 做一次鏈式微分。目標含 setup、hold、slew、cap、簡化 leakage 和 buffer 成本。訓練另加入位置及隨進度增強的離散化項。對 $N_g>1$ 的元件使用 $(1-\sum_i p_{gi}^2)/(1-1/N_g)$。

每五步和最後一步用 argmax 評估候選。評估採離散時序與功耗近似，沒有把所有訓練正則項算進檢查點分數。若沒有優於初始設計的離散解，工具明確報錯。最佳解再做 slew 修復。

**原地空間不足時仍可加大。** 允許移動的模式先保留較寬候選，最後嘗試相鄰列轉移與順序保持的排列。列段仍放不下時才縮小或回退部分選擇。插入 buffer 則須在合法化後找到足寬空隙，與目標相距超過 2,700 DBU 的位置會略過。最終以重繞結果為準。
