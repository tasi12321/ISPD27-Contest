# 重要筆記

- 初次設定：有 `.gz` 的 benchmark 要先解壓
  `for b in coralnpu nyuzi aes/scan jpeg/scan; do gunzip -k benchmarks/$b/input.def.gz benchmarks/$b/input.v.gz; done`
- 每次進容器先執行：`unset OPENROAD_EXE`
