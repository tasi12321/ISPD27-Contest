# halfadder 產生腳本

產生 `benchmarks/halfadder/` 的 `input.def` 和 `input.v`。在 repo 根目錄、容器裡執行：

```
openroad -exit tools/halfadder/gen_halfadder.tcl     # halfadder_pre.v -> input.def
openroad -exit tools/halfadder/gen_halfadder_v.tcl   # input.def -> input.v
```

- `halfadder_pre.v`：手寫的 CTS 前 netlist
- `gen_halfadder.tcl`：floorplan、tapcell、PDN、placement、CTS，寫出 DEF
- `gen_halfadder_v.tcl`：讀回 DEF 寫 Verilog（不含 VDD/VSS port 和 TAPCELL）
