---
name: drawing-artifact-ingest-normalize
description: "把新产出的绘图/截图产物批处理入库：时间归一化、哈希消歧重命名、元数据注入与派生缩略图，原图只读保留。"
---

# 绘图产物入库与归一化

## 适用场景
新一批截图或绘图产物落在 Pictures/Screenshots 这类扁平目录，文件名只到分钟、无生成元数据、需要归档与后续分发时。

## 步骤
1. 只读扫描源目录，对每张图计算 SHA-256 前8位；用 `mtime(UTC)→本地时区` 换算文件名时间，禁止直接信任文件名时间。
2. 目标命名统一为 `YYYYMMDD-HHMMSS_<hash8>.png`；与既有文件哈希相同的直接跳过（计入 duplicate），不要覆盖，也不要生成 `_1` 这类序号后缀。
3. 把 prompt/model/params/source 写入 PNG tEXt 键值对，同时写一份 sidecar JSON（同名 .json），任一方失败要记录到 manifest 而不是静默忽略。
4. 生成派生层：`derived/thumb/`（长边≤512）与 `derived/preview/`（长边≤1600，可选水印），原图始终不修改。
5. 输出 manifest.json，记录 原路径→新路径、hash、字节数、派生清单、失败原因。

## 检查清单
- [ ] 同分钟多张图不再出现 `_1` 冲突
- [ ] 每张入库图都能读出 prompt 与 model 字段
- [ ] 原图字节数与入库前一致（只读保证）
- [ ] 按文件名排序与按 mtime 排序结果一致
- [ ] 重跑一次不产生新文件（幂等）
