# GPU 運算與精度選擇

**已有足夠顯存的 AES 實驗建議以 compact FP64 當基準。** 若目標是壓低顯存，FP32 配合融合 LUT 最省。下面三個試驗衡量不同範圍，不能把加速比相乘。

## 由 CPU 移到 GPU

[第一組 AES 測試](../results/gpu/aes_cpu_cuda.json) 使用三個 CPU threads，計算三角落 setup 和 hold 的前後向。三輪中位數由 1.768 秒降為 0.641 秒，約 2.76 倍。FP64 最大 slack 差 $4.55\times10^{-13}$ ps，最大 logit 梯度差 $5.68\times10^{-12}$。這一組不含後來的 Steiner buffering。

## 融合 Steiner 分支

[branch_cuda.py](../branch_cuda.py) 按組合邏輯層和分支深度排列輸入。前向每個 lane 處理一個 rise 或 fall，並計算略過與插入候選。反向倒序處理深度，重算局部斜率，以 atomic add 累加共用父節點梯度。只支援目前兩種 buffer 與一階梯度。

[AES 分支對照](../results/gpu/aes_branches.json) 在同一張卡上交替量測 PyTorch 與 Triton。三輪中位數由 2.670 降至 0.942 秒，約 2.83 倍。最大 slack 差 $3.41\times10^{-13}$ ps，四組梯度最大絕對差 $2.36\times10^{-12}$。

## 精度與 cell LUT

[benchmark_precision.py](../benchmark_precision.py) 用固定種子的同一批擾動，包含 sizing、buffer logits、buffer 座標和元件位置。每種設定重新校準，暖機一次後重複三輪，每輪同步 CUDA。每組的梯度目標是受約束端點 slack 總和。JPEG 不包含輸出 hold。

| 設計與設定 | 六組前後向中位數 (s) | 對 FP64 最大 slack 差 (ps) | 最大相對梯度誤差 |
|---|---:|---:|---:|
| [AES](../results/gpu/aes_precision.json) FP64 | 1.168 | — | — |
| AES FP32 | 1.394 | 0.000454 | 4.97 × 10⁻⁶ |
| AES FP32 融合 | 1.089 | 0.000454 | 5.73 × 10⁻⁶ |
| [JPEG](../results/gpu/jpeg_precision.json) FP64 | 1.650 | — | — |
| JPEG FP32 | 1.665 | 0.001152 | 8.10 × 10⁻⁴ |
| JPEG FP32 融合 | 1.392 | 0.001152 | 8.10 × 10⁻⁴ |

相對誤差按每組 $\|g-g_{64}\|_2/\|g_{64}\|_2$ 計算，再取四組最大值，兩個設計都出現在元件位置。融合 cell 查表直接讀取共享格點，反傳時重算雙線性插值斜率，省去部分中間張量。這裡沒有把二維 LUT 改成論文式 20 的加法回歸。

```bash
runs/diffopt/cu118/bin/python -m diffopt.benchmark_precision aes runs/diffopt/aes runs/diffopt/aes_compare.json --include-fused
runs/diffopt/cu118/bin/python -m diffopt.benchmark_precision jpeg runs/diffopt/jpeg_clk runs/diffopt/jpeg_compare.json --include-fused
```

各精度按固定順序執行且主機另有工作。單一擾動下的誤差不能代表 Adam 多輪累積的差異。AES 完整最佳化與寫檔從 FP64 的 47.57 秒變為 FP32 融合的 54.96 秒。查看[完整計時與分數](experimental_results.md)再決定是否切換。
