---
name: project-park
description: Use when 用户要求停放项目、冷归档项目、清理项目目录只留空工作区、或检查项目的 Git/Git Server/大文件网盘备份与 DSH 会话归档时。触发词：停放项目、项目停放、项目归档、冷归档、清理项目目录、清空项目保留工作区、检查项目 git 和会话、project-park。
---

# 项目停放与目录清空（Git / 百度网盘 / DSH 会话）

把一个暂时不开发的项目安全收尾并释放磁盘空间：**盘点 Git 与大文件 → 归档 DSH 会话 → 提交/建本地 gitserver 并推送 → 大文件传百度网盘 → 校验备份后清空目录，保留空目录壳并给 DSH 工作区打归档标记以便日后一键还原**。

底层细节直接复用已有技能，不在此重复：
- 裸库双推 / Git LFS / Codeup 断连：`local-git-archive-server`（注意本机权威裸库根是 `/mnt/Storage/gitserver/`，不是旧文档里的 `~/GitServer`）
- 百度网盘登录与故障排查：`baidupcs-download-pipeline`（注意本机命令名是 `/usr/bin/baidupcs`，不是 `BaiduPCS-Go`）

## 铁律

1. **先全盘只读盘点，再分闸动手**：盘点阶段不改任何文件、不归档、不删东西；建库/推送/上传/清理前亮清单确认。
2. **零丢失闸门（删前必证）**：目录内每个文件在删除前，必须落入以下三类之一且有核验记录：
   - **已入 Git 且远端一致**：`git status` 干净、无未推分支/tag/stash、子模块已推、`git ls-remote` 远端 SHA 匹配本地 `HEAD`；推到 `/mnt/Storage/gitserver/` 且含 LFS 时 `python3 /mnt/Storage/gitserver/tools/audit-lfs.py <name>` 通过。
   - **已传百度网盘且校验一致**：`baidupcs ls` 确认远端文件存在、大小非 0 且与本地一致。
   - **明确可再生的构建缓存**：见 §5 缓存白名单。
   - **无备份的本地独有文件**（如 `.env`、凭据、未入库个人笔记/独有素材）：**绝不自动删**，单列清单问用户（传网盘 / 移走 / 保留 / 确认删除）。
3. **保留空目录壳 + 保留 DSH 工作区并标记归档**：清空目录内容，但**保留项目根目录本身为空目录**，也不删 `~/.dsh/storages/workspace.json` 中的工作区条目。清空后通过 `scripts/dsh-sessions.mjs set-archived "$PROJECT" true`（或侧边栏工作区右键「归档工作区」）给该工作区打上 `archived` 标记：它仍留在工作区列表，但排到未归档工作区之后，默认「隐藏已归档」过滤器下连同其会话一起隐藏，切到显示已归档时文件夹与名字置灰。日后恢复时右键「取消归档工作区」，再 `git clone <remote> .` 原位还原。
4. **DSH 会话归档只走活 RPC、不碰运行中会话**：一律用本技能自带的 `scripts/dsh-sessions.mjs` 调 `127.0.0.1:10001` 的 `workspace/archiveSession`（不手改运行中的 `workspace.json`，不传 `stopActivity: true`）。仅对 `bucket=auto-trash`（未运行 + 未置顶 + 0 用户提问或 0 助手回复）可直接归档；其余会话列分类表请用户确认。
5. **遵守 `/mnt/Storage/gitserver/` 提交闸门**：新建裸库必须跑 `sh hooks/install.sh`（装 `pre-receive` 与 `logAllRefUpdates=always`）。`pre-receive` 拒收构建缓存、安装包/签名材料、密钥以及 >50MB 非 LFS blob；大素材走 LFS（复制 `/mnt/Storage/gitserver/lfs-template.gitattributes`）或分流百度网盘。

## 阶段 1：只读盘点

一次并行收集四类事实（记下 `<项目目录>` 绝对路径，如 `/mnt/Storage/projects/Foo`）：

### 1.1 Git 与 Git Server 状态

```bash
PROJECT="<项目目录>"
NAME="$(basename "$PROJECT")"
git -C "$PROJECT" rev-parse --is-inside-work-tree 2>&1 || true
git -C "$PROJECT" remote -v 2>/dev/null || true
git -C "$PROJECT" status --short --branch 2>/dev/null || true
git -C "$PROJECT" stash list 2>/dev/null || true
git -C "$PROJECT" submodule status 2>/dev/null || true
git -C "$PROJECT" lfs ls-files 2>/dev/null | head -n 20 || true
ls -d /mnt/Storage/gitserver/*.git 2>/dev/null | grep -iF "/${NAME}.git" || echo 'no matching bare repo in /mnt/Storage/gitserver'
```

**是否值得变成 Git（当目录不是 Git 仓库时）**：
- **值得**：含自写源码、脚本、配置、文档或持续迭代的工程结构。
- **不值得**：纯安装包/ISO/解压成品、一次性临时目录、纯原始影音/大二进制资产集、或已完整属于别的仓库的副本 → 不建 Git，按需传百度网盘或直接确认清理。

### 1.2 大文件（≥ 50MB）与可再生缓存

```bash
find "$PROJECT" -path '*/.git' -prune -o -type f -size +50M -printf '%s\t%p\n' 2>/dev/null | sort -rn | head -n 50
du -h --max-depth=2 "$PROJECT" 2>/dev/null | sort -hr | head -n 20; df -h /mnt/Storage
```

- 区分三类 ≥ 50MB 文件：① 可再生缓存/构建产物（直接删，不进 Git 也不传网盘）；② 工程素材（UE/Unity 等，可走 Git LFS 或分流网盘）；③ 成品包/录像/原始资产/安装包（分流百度网盘 `/Backup/projects/<项目名>/`）。

### 1.3 DSH 会话盘点

脚本路径：`~/.dsh/skills/project-park/scripts/dsh-sessions.mjs`。

```bash
node ~/.dsh/skills/project-park/scripts/dsh-sessions.mjs list "$PROJECT"
# 对摘要不足以判断是否完结的会话，补看末尾几轮：
node ~/.dsh/skills/project-park/scripts/dsh-sessions.mjs inspect <sessionId> 12
```

若输出 `found: false`（未登记 DSH 工作区）则直接跳过会话归档；否则把未归档会话分三档汇总给用户：
1. **完全垃圾（`auto-trash`：0 提问/0 回复、未运行未置顶）** → 标注将直接归档；另有明显无用测试/重复废会话（`review`）标为建议归档。
2. **有一定作用且已处理完** → 建议归档（历史永久留在 `sessions.db`，仅从侧边栏折叠）。
3. **没处理完 / 仍有待办** → 逐条列出进度摘要，问用户：**接着进行（暂停本次停放）** 还是 **先保留未归档**。

向用户输出一份紧凑盘点表（Git 现状与是否建库建议 + ≥50MB 文件清单 + 未入库本地独有文件 + DSH 会话分类表），拿到确认再进阶段 2–5。

## 阶段 2：处理 DSH 会话

- 这里只归档会话（`workspace/archiveSession`）；工作区自身的 `archived` 标记是另一件事，只在阶段 5 清空目录后设置。
- `auto-trash`（未运行、未置顶、0 提问或 0 回复）直接归档；其余经用户确认的已完成/无用会话一并归档：

```bash
node ~/.dsh/skills/project-park/scripts/dsh-sessions.mjs archive <sid1> <sid2> ...
```

- 若用户决定对某条未完成会话「接着进行」，立即暂停停放流程、保留目录不动。
- 当前正在执行的会话（`running: true`）绝不尝试归档；全部停放完成后由用户自行关闭或归档。

## 阶段 3：Git 提交、建 Git Server 与推送

1. **若不是 Git 但用户确认值得变 Git**：
   - 先写 `.gitignore`（排除缓存、构建产物、密钥与已决定分流网盘的大文件），若需 LFS 则复制 `/mnt/Storage/gitserver/lfs-template.gitattributes` 为 `.gitattributes`。
   - `git -C "$PROJECT" init && git -C "$PROJECT" add -A && git -C "$PROJECT" commit -m "archive: <简述> ($(date +%F))"`。
2. **若已是 Git**：
   - 检查未跟踪/改动文件：缓存与待传网盘大文件写进 `.gitignore`（不塞进提交）；密钥（`.env` 等）绝不 `git add`；正常文档与代码提交：
     `git -C "$PROJECT" status --short` 核对后 `git add` + `git commit -m "archive: <简述> ($(date +%F))"`。
3. **远端与本地 Git Server**：
   - 已有远端（远程 Git 或已有 `/mnt/Storage/gitserver/<name>.git`）：询问是否推送，确认后推送所有分支与标签（Codeup 断连或 LFS 对象缺口按 `local-git-archive-server` 处理）。
   - **尚未接入本地 Git Server**（含完全无远端、或仅有外部远程而无本地裸库）：先核对 `/mnt/Storage/gitserver/` 现有裸库与 `AGENTS.md`（防别名重复建库），再询问用户是否新建 `/mnt/Storage/gitserver/<name>.git`；确认后：

```bash
git init --bare "/mnt/Storage/gitserver/${NAME}.git"
(cd /mnt/Storage/gitserver && sh hooks/install.sh)
git -C "$PROJECT" remote add local "/mnt/Storage/gitserver/${NAME}.git"
git -C "$PROJECT" push -u local --all
git -C "$PROJECT" push local --tags
```

4. **推送后核验（缺一不可）**：

```bash
git -C "$PROJECT" status --short
git -C "$PROJECT" log --branches --not --remotes --oneline
git -C "$PROJECT" stash list
git -C "$PROJECT" submodule foreach --recursive 'git status --short; git log --branches --not --remotes --oneline'
git -C "$PROJECT" rev-parse HEAD
git -C "$PROJECT" ls-remote --heads <remote>
# 若推到 /mnt/Storage/gitserver 且仓库用了 LFS：
python3 /mnt/Storage/gitserver/tools/audit-lfs.py "$NAME"
```

## 阶段 4：大文件 / 非 Git 资产上传百度网盘

仅在存在待传文件且用户确认时执行（先确认登录态与远端目录）：

```bash
baidupcs who
REMOTE_DIR="/Backup/projects/${NAME}"
baidupcs mkdir "$REMOTE_DIR" 2>/dev/null || true
baidupcs upload --policy skip <本地文件或目录...> "$REMOTE_DIR"
```

- 体积大/耗时长的上传放到后台任务并把输出重定向到 `~/.dsh/tmp/park-upload-${NAME}.log`，完成后用 `job_output` 收结果。
- **上传后核验**：`baidupcs ls "$REMOTE_DIR"` 核对每个文件名存在且体积非 0、与本地匹配；发现 0B 或失败项必须重传通过后再进阶段 5。

## 阶段 5：安全清空目录（保留空壳与 DSH 工作区）

### 可再生缓存白名单（可直接删）

`node_modules`、`Intermediate`、`DerivedDataCache`、`Saved`、`Library`、`Temp`、`Logs`、`obj`、`bin`、`target`、`dist`、`build`、`out`、`__pycache__`、`.pytest_cache`、`.venv`、`.vs`、`.idea`、`.cache`、`.zvec-grep`、`.playwright-mcp`、`CMakeFiles`、`ArchivedBuilds`。

### 清空前最后核对

1. 确认阶段 3（Git 远端 SHA + 无未推分支/stash/子模块 + LFS 体检）与阶段 4（网盘文件存在且大小一致）全部通过。
2. 列出所有**既不在 Git HEAD、也不在网盘清单、也不在缓存白名单**里的本地独有文件（如 `.env`、个人资料）。有这类文件时停下来让用户决定每一项：传网盘 / 移走 / 保留在目录内 / 确认删除。
3. 确认无遗漏后，删除项目目录内的 `.git`、所有已备份内容与缓存，**保留 `$PROJECT` 目录本身**（不删该目录、不动 `~/.dsh/storages/workspace.json`）：

```bash
# 护栏：禁止对 /、$HOME 或项目容器根目录（如 /mnt/Storage/projects）执行清空
test -n "$PROJECT" && test "$PROJECT" != "/" && test "$PROJECT" != "$HOME" && test "$PROJECT" != "/mnt/Storage/projects"
# 仅当全部条目均已确认无未备份残留时清空目录内容（保留目录本身）：
find "$PROJECT" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
# 若有用户明确要求保留的独有文件（如 .env），先移到 ~/.dsh/tmp/park-keep-${NAME}/，清空后再移回，或逐项删除其余条目。
ls -la "$PROJECT"
```

清空完成后给工作区打归档标记并核对（要求生产实例已包含 `workspace/setArchived`；也可直接在侧边栏工作区右键「归档工作区」）：

```bash
node ~/.dsh/skills/project-park/scripts/dsh-sessions.mjs set-archived "$PROJECT" true
# 输出应为 {"workspaceId":"...","path":"...","archived":true}
```

## 交付回执

停放完成后，把以下信息一次性交给用户（便于以后快速部署回来）：

- **项目目录与工作区**：路径（确认目录已保留为空壳 / 或注明保留的独有文件）+ DSH `workspaceId` 保留未删。
- **工作区归档标记**：`archived: true`（已排到列表最后、默认过滤器隐藏）；恢复时在工作区右键「取消归档工作区」或 `dsh-sessions.mjs set-archived "$PROJECT" false`，再按下面的命令还原。
- **Git 存档**：remote 列表（local gitserver / 远程）、分支、最终 commit SHA、一键还原命令：
  `git clone <remote_url> "<项目目录>"`（或 `cd "<项目目录>" && git clone <remote_url> .`）。
- **百度网盘存档**：远端路径与已校验文件清单（无则写「无」）。
- **DSH 会话**：已归档数量与 ID 摘要 / 仍保留的未完成会话。
