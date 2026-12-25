---
name: image-archive-naming
description: "统一的图片归档命名与清单规范：秒级时间戳+时区、按日期分桶、JSONL 清单含 sha256 与来源元数据，保证可追溯、可去重、可迁移。"
---

## 适用场景
需要长期保存、跨机迁移或需要事后追溯来源（提示词/模型/参数）的图片产物：截图、AI 绘图输出、批量导出图。

## 命名规范
1. 目录：`<root>/<YYYY>/<YYYY-MM-DD>/`，日期用本地时区；跨时区材料统一写入清单的 `tz_offset`，不改目录。
2. 文件名：`<YYYY-MM-DD>T<HH-MM-SS>[_<seq>][_<tag>].png`，秒级精度；同秒冲突用 `_01`、`_02` 的定长序号，禁止裸 `_1` 这类语义不明的后缀。
3. `<tag>` 取受控小写词表（如 `shot` / `gen` / `edit` / `export`），不要用自由文本。
4. 原始文件名不丢弃：写入清单 `original_name` 字段，而非拼进新文件名。

## 清单（manifest.jsonl）
每条一行 JSON，至少包含：`path`、`sha256`、`size`、`mtime_utc`、`tz_offset`、`tag`、`original_path`，生成图追加 `prompt`/`model`/`params`/`session_id`。清单自身也计算哈希，作为归档链根。

## 检查清单
- [ ] 全部文件秒级时间唯一，无 `_1` 式冲突后缀
- [ ] 文件名时间与 mtime 的差值等于声明的 tz_offset
- [ ] 清单覆盖目录内 100% 文件，双向无孤儿
- [ ] 重复 sha256 已标注为副本而非重复入库
- [ ] 整理操作为 dry-run 后再 apply，且保留 original_path 可回滚
