---
name: project-inspection-archive
description: Use when 用户要求巡检所有 DSH 工作区/项目、找出很久没动的项目、总结未归档会话（用户可能把“会话”误写成“绘画”）、检查项目的 Git/Git Server/提交状态与大文件，或决定哪些项目/会话该归档时。触发词：巡检项目、项目巡检、哪些项目很久没动、20 天没动、未归档会话总结、绘画未归档、项目归档检查、Git Server 检查、大文件检查、project-inspection-archive。
---

# 项目巡检与归档（只读盘点 → 用户确认后再归档）

对所有 DSH 注册工作区做一次只读巡检，回答：
1. 最近 N 天（默认 20）哪些工作区完全没动过（文件、Git 提交、会话都没变）？
2. 各工作区有哪些未归档会话？每个会话大致在做什么？
3. 哪些 Git 仓库有未提交/未推/未接本地 Git Server/落后等问题？
4. 有没有 ≥50 MiB 的大文件？
5. 哪些沉睡项目和会话适合归档？

本技能只做巡检和建议；真正停放/清空项目走 `project-park`，裸库/LFS/双推细节走 `local-git-archive-server`，百度网盘走 `baidupcs-download-pipeline`。默认只读：不改文件、不提交、不推送、不归档、不删除。

## 运行巡检

```bash
python3 ~/.dsh/skills/project-inspection-archive/scripts/inspect_workspace.py
```

常用参数：
- `--days 20`：活跃窗口天数。
- `--large-mb 50`：大文件阈值 MiB（默认 50，与 gitserver 闸门一致）。
- `--limit 12`：每类展示条数（默认 12；大文件至少展示 20 条）。
- `--json`：输出完整 JSON（含全部会话候选、仓库状态、大文件列表），便于二次处理。
- `--root <目录>`：只巡检指定目录，可重复；用于单项目快速检查。
- `--jobs 6`：并行扫描/检查数。
- `--scan-timeout 10`：单个工作区文件扫描超时秒数。
- `--git-status-timeout 3`：单个仓库 `git status` 超时秒数。
- `--gitserver /mnt/Storage/gitserver`：本地 Git Server 裸库根目录（也可用 `DSH_GITSERVER_ROOT`）。

脚本行为：
- 工作区来自 `~/.dsh/storages/workspace.json`，默认排除 `~/.dsh`、`/tmp`、`/`；并发扫描文件 mtime、仓库最近提交、会话最近事件时间（`sessions.db`，经 `scripts/session_index.mjs`；失败时回退文件 mtime 并给出警告）。
- Git 检查：每个工作区向下最多 2 层找仓库，收集分支、上游、领先/落后、未提交/未跟踪、stash、remote；按 remote URL 或 `<repo名>.git` 匹配 `/mnt/Storage/gitserver` 裸库，比较分支/tag 是否已同步。`git status` 超时会明确标出，不会假装干净。
- 未归档会话：列出 20 天无活动的未归档候选（排除当前会话）；对沉寂工作区列出全部未归档会话；调用 `session_index.mjs --details` 补充标题、首条用户提问、最后一条助手回复、事件数。
- 大文件：列出 ≥ 阈值的文件（按大小排序）。
- 用户说的“绘画”按“会话”处理；本脚本不扫描图片目录。

一次全量巡检约 15–25 秒（34 个工作区）；不要反复重复跑，先看已有输出。

## 向用户汇报

先给结论，再列明细：
1. **沉寂工作区**：`N 天无变动工作区` 列表（路径、最近活动时间、未归档会话数），逐项询问是否归档。若为空，说明当前窗口内所有工作区都有活动；可提议用更大的 `--days` 再查。
2. **Git / Git Server 需要处理项**：按仓库列 flags 和建议动作（见下）。
3. **未归档会话**：按工作区分组，逐条给出标题 + 首问/末答摘要 + 归档建议；有内容或可能未完成的必须让用户确认。
4. **大文件**：列最大几项并说明处理方式；完整清单用 `--json` 或 `--limit` 调整。

## Git 问题与处理

- **未提交/未跟踪**：先 `git -C <repo> status --short` 核对；缓存/构建产物/密钥（`.env` 等）/待传网盘大文件不要进提交；确认后 `git add` + `git commit`。
- **领先远端**：确认后 `git push`（若推送 gitserver，见下一项）。
- **落后远端**：工作区干净时确认后 `git pull --rebase`。
- **无上游跟踪分支**：先确认该分支是否要保留；需要则设置 upstream 或推送到本地 gitserver。
- **本地 Git Server 无对应裸库**：先核对 `/mnt/Storage/gitserver/*.git` 防别名重复；用户同意后按 `project-park` 阶段 3 建库：`git init --bare /mnt/Storage/gitserver/<name>.git` → `(cd /mnt/Storage/gitserver && sh hooks/install.sh)` → `git remote add local ...` → `git push -u local --all` → `git push local --tags`。
- **本地 Git Server 有裸库但未接 remote**：确认后加 remote 并推送所有分支/tag；不要默认改写历史。
- **本地 Git Server 未同步 N 分支/M tag**：确认后推送缺失分支/tag（`git push <remote> --all` / `--tags`）；先看 `git log --branches --not --remotes --oneline` 核对。
- **`git status` 超时**：仓库过大（如 PsShowcase），巡检无法确认是否干净；归档/清空前必须单独给足时间跑 `git status`，或查 `.git` 状态，不能当干净处理。
- **stash 非空**：`git stash list` 给用户看，确认是否需要保留/应用后再处理。
- Codeup 断连、LFS 对象缺口、双推：走 `local-git-archive-server`。

## 未归档会话的确认与归档

1. 脚本里的 `[可直接归档候选]` 只是启发式（未置顶、事件 ≤50 且无用户提问或无助手回复），**不能直接据此归档**。
2. 对每个待归档工作区运行 project-park 的活 RPC 脚本复核：
   ```bash
   node ~/.dsh/skills/project-park/scripts/dsh-sessions.mjs list "$PROJECT"
   ```
   只有 `bucket=auto-trash`（未运行、未置顶、0 提问或 0 回复）才可直接归档；其余（`review`）按摘要给用户确认。
3. 摘要不够判断是否完结时：`node ~/.dsh/skills/project-park/scripts/dsh-sessions.mjs inspect <sessionId> 12`。
4. 归档只用活 RPC：
   ```bash
   node ~/.dsh/skills/project-park/scripts/dsh-sessions.mjs archive <sid1> <sid2> ...
   ```
   归档可逆（只从侧边栏隐藏，不删 `sessions.db`）。**绝不归档当前会话或运行中会话**；不手改运行中的 `workspace.json`；不传 `stopActivity: true`。
5. 未完成/仍有待办的会话：先问用户是继续做还是保留未归档，不要归档。

## 大文件处理

- 先区分：① 可再生缓存/构建产物（确认后可清理）；② 工程素材（UE/Unity 等，走 Git LFS 或分流网盘）；③ 安装包/录像/原始资产（分流百度网盘 `/Backup/projects/<name>/`）。
- `/mnt/Storage/gitserver` 的 pre-receive 会拒收 >50 MB 且不是 LFS 指针的 blob；大素材走 LFS（复制 `/mnt/Storage/gitserver/lfs-template.gitattributes`）或传网盘。
- 上传用 `/usr/bin/baidupcs`，细节见 `baidupcs-download-pipeline`；上传后核对远端文件存在、大小非 0 且与本地一致。
- 删除/上传前都要用户确认；不要自动清理任何项目文件。

## 沉寂项目归档

用户确认要停放某个沉睡项目时，读取并遵循 `project-park` 技能的完整阶段（只读盘点 → 会话归档 → Git 提交/建 gitserver 推送 → 大文件传网盘 → 校验后清空目录保留空壳）。如果用户只是想把项目从侧边栏收起、不想清空目录，只做会话归档，不要删文件。

## 红线

- 巡检阶段只读；所有写操作（提交、推送、建裸库、上传网盘、归档会话、清空目录）先亮清单并取得用户确认（`auto-trash` 会话按 project-park 规则处理）。
- 不删项目目录、不动 `~/.dsh/storages/workspace.json`；清空目录只属于 `project-park` 且必须过零丢失闸门。
- 不把“绘画”当图片处理；用户说的是“会话”。

## 自检

- 脚本语法：`python3 -m py_compile .../inspect_workspace.py`、`node --check .../session_index.mjs`。
- 单项目：`python3 ~/.dsh/skills/project-inspection-archive/scripts/inspect_workspace.py --root <项目目录>`。
- 全量：不带参数运行；确认输出包含活跃/沉寂工作区、Git 检查、未归档会话摘要、大文件四节且无警告（或解释警告）。
