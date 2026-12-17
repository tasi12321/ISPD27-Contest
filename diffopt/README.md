# DiffOpt v0.1 · 可微分閘尺寸、緩衝器與位置最佳化

這是實作論文三階段流程前的研究基準。AES 和 JPEG 功能模式已通過本機競賽 evaluator 的設計、重繞和計時檢查。AES 最高計時分數為 **1.052917**（compact FP64），JPEG 為 **1.178758**（compact FP64）。這些是公開案例的暫定分數。Nyuzi 已建圖，尚未最佳化。兩個 scan 案例與 Coral NPU 尚未支援。

## 先看數據

[18 組實驗總表](results/summary.csv) · [封存內容與限制](results/README.md) · [30 項回歸測試](results/regression.txt)

從 repo 根目錄執行 `python3 diffopt/results/verify.py` 即可核對分數，不需 GPU、Docker 或原本的 runs 目錄。7 組含實測時間，另 11 組僅供不計時的演算法比較。重新驗證合法性及計時需從原始設計重跑。

## 技術報告

| 文件 | 回答的問題 |
|---|---|
| [系統架構](docs/architecture.md) | 資料如何在 OpenROAD、CPU、GPU 與 evaluator 之間傳遞？ |
| [論文對照](docs/paper_comparison.md) | 哪些差異屬於方法本身，哪些來自競賽？ |
| [演算法](docs/algorithm.md) | 時序、機率、緩衝與位置的梯度如何計算？ |
| [GPU 最佳化](docs/gpu_optimization.md) | 精度和融合核心影響哪些計算？ |
| [顯存分析](docs/memory_analysis.md) | 量測涵蓋哪些張量，大型設計能否直接外推？ |
| [實驗結果](docs/experimental_results.md) | 各次改動的分數、時間和品質如何比較？ |
| [後續計畫](docs/roadmap.md) | 下一版怎麼驗證三階段重建的效果？ |

[開發實驗筆記](docs/lab_notes.md) 保留各階段命令、模型限制與早期試驗細節。

## 重跑 GPU 最佳化

以下用本機 WSL2、GTX 1650 Ti 和 `udxs/ispd27:v2`。需要 Docker、WSL CUDA 驅動、可讀的 Python 開發標頭與 `runs/diffopt/cu118` 虛擬環境。測試組合為 Python 3.10、PyTorch 2.6.0+cu118、Triton 3.2。可用以下命令在新環境建立相同的套件組合。

```bash
python3.10 -m venv runs/diffopt/cu118
runs/diffopt/cu118/bin/python -m pip install torch==2.6.0 --index-url https://download.pytorch.org/whl/cu118
runs/diffopt/cu118/bin/python -m pip install triton==3.2.0
```

每個 run 名稱需尚未存在。`wsl_timed.sh` 依次接受名稱、設計、STA 模式和浮點精度，使用 40 步 Adam 與 Steiner buffering。

```bash
bash diffopt/wsl_timed.sh trial_aes aes compact fp64
bash diffopt/wsl_timed.sh trial_crpr aes crpr fp64
DIFF_FUSED_LUT=1 bash diffopt/wsl_timed.sh trial_small aes compact fp32
bash diffopt/wsl_timed.sh trial_jpeg jpeg compact fp64
```

結果在 `runs/diffopt/<名稱>/evaluation/`。保留 `tool.log` 及 `tool/diffopt.*/result/adam.json` 以比對模型預測。直接使用 `run.sh` 時，AES 預設為單次 VT 試驗，需明確設 `DIFF_AES_METHOD=steiner` 才會進入同一條 Adam 流程。JPEG 只接受 compact 或 auto。

## 回歸測試

在有 OpenROAD 的競賽容器內從 repo 根目錄匯出以下資料。使用新目錄或保留既有匯出，避免覆寫實驗。

```bash
export PATH=/install/OpenROAD/bin:$PATH
bash diffopt/extract.sh halfadder runs/diffopt/ha
bash diffopt/extract.sh aes runs/diffopt/aes
bash diffopt/extract.sh jpeg runs/diffopt/jpeg_clk
```

回到有 GPU 的主機，從同一 repo 執行以下命令。缺少匯出或 CUDA 時部分測試會跳過，請檢查測試結尾。

```bash
TRITON_LIBCUDA_PATH=/usr/lib/wsl/lib TRITON_CACHE_DIR="$PWD/runs/diffopt/triton-cache" \
  runs/diffopt/cu118/bin/python -m unittest diffopt.test_diffopt -v
```
