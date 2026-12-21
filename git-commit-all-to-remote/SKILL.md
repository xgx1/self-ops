---
name: git-commit-all-to-remote
description: Use when 用户要求把当前 git 分支的全部内容提交并推送到远程（全部提交到远程、将当前git分支内容全部提交到远程、当前分支内容全部提交、把改动全部提交推送、commit all and push）。触发词：全部提交到远程、全部内容提交到远程、提交当前分支全部内容、git 全部提交到远程。
---

# 当前分支全部内容提交到远程

用户说「把当前 git 分支的内容全部提交到远程」时：把当前分支的全部改动做一次提交并推送到远端，然后回读远端确认推送成功。

「全部」= 已跟踪文件的修改/删除 + **用户确认过的**未跟踪文件。不含被 .gitignore 忽略的产物，不含需要用户裁决的内容。

## 铁律

1. **未跟踪文件先列清单、等确认**：跑 `git -c core.quotePath=false ls-files --others --exclude-standard`，把清单给用户，确认后才 `git add`。用户说「全部」不等于授权提交他没见过的文件（草稿、导出物、凭据）。绝不用 `-f` 绕过 .gitignore。
2. **不 force push、不 reset、不换分支**：push 被拒就停下，把远端多了哪些提交报给用户。
3. **子模块先推、父仓后推**：子模块有改动就先在子模块里走同样流程（提交+推送），再让父仓记录新指针并推送；子模块推失败就不提交父仓指针。
4. **进行中的 merge / rebase / cherry-pick / 未解冲突** → 停，报告状态，不在半成品上提交。
5. **敏感文件先问**：改动里出现 `.env*`、`*.key`、`*.pem`、`*credential*`、`*secret*`、`token` 之类，单独点名让用户确认，未经确认不提交。
6. **提交信息如实**：用户给了就用原话；没给就看 `git log -10 --oneline` 照仓库风格概括本次改动，不写「update」之类空话。
7. **无事可做直说**：没改动且不领先远端 → 报「无改动、无需推送」，不造空提交。

## 步骤

### 1. 确认仓库与分支状态

```bash
git rev-parse --show-toplevel
git rev-parse --abbrev-ref HEAD          # 必须是分支名；detached HEAD 停下问用户
git status --short --branch
git log --oneline -5
```

看 `git status` 是否提示 merge / rebase / cherry-pick 进行中；有就停下报告。

### 2. 盘点全部改动

```bash
git -c core.quotePath=false status --short
git -c core.quotePath=false ls-files --others --exclude-standard   # 未跟踪文件
git diff --stat
git diff --cached --stat
git submodule status --recursive
```

- 未跟踪文件 → 把完整清单交给用户确认（铁律 1）。
- 清单里发现敏感文件 → 点名确认（铁律 5）。

### 3. 处理子模块（有则先做）

```bash
git -C <sub> status --short --branch
git -C <sub> log --oneline -3
git -C <sub> rev-parse --abbrev-ref --symbolic-full-name @{u}   # 有没有 upstream
```

- 子模块处于 detached HEAD 或没有 upstream → 停，问用户。
- 按本技能第 4–6 步在子模块里提交并推送；确认推送成功后再继续父仓。

### 4. 暂存并核对

用户确认未跟踪文件后：

```bash
git add -A
git -c core.quotePath=false status --short   # 再核对：暂存清单是否与确认的一致
```

出现意外条目 → 立刻停下问用户，不要先 `git reset` 再偷偷继续。

### 5. 提交

```bash
git commit -m "<提交信息>"
```

- 多行提交信息用 `git commit -F <临时文件>`。
- 钩子失败：把原始报错报给用户，不擅自 `--no-verify`。

### 6. 推送

```bash
git rev-parse --abbrev-ref --symbolic-full-name @{u}
git push
```

- 没有 upstream：`git remote -v` 看有几个 remote；只有一个就用它 `git push -u <remote> HEAD:<当前分支>`；多个或判断不了 → 问用户。
- push 被拒（non-fast-forward）：`git fetch <remote> <分支>` 后看 `git log --oneline HEAD..<remote>/<分支>`，把差距报给用户并问怎么办 —— **绝不 force push**。需要整合冲突时按 `git-pull-commit-push` 的流程处理。

### 7. 验证推送结果

```bash
git fetch <remote> <分支>
git rev-parse HEAD
git rev-parse <remote>/<分支>
git status --short      # 应为空
```

两个 sha 相同才算推送成功。

## 汇报

一行结论 + 小表：

| 项 | 值 |
|---|---|
| 仓库 / 分支 | / |
| 提交 | `<sha>` 提交信息 |
| 推送 | `<remote>/<分支>`，`<旧 sha> → <新 sha>` |
| 纳入的文件 | N 个（未跟踪已确认：...） |
| 子模块 | 无 / 各自的 sha 与推送结果 |
| 未做 / 未纳入 | ... |

## 常见坑

- 先 `git add -A` 再看有什么 → 未跟踪草稿或凭据被带进提交。先列清单。
- 中文路径只按默认 `git status` 输出抄 → 路径被转义、`git add` 匹配不上漏文件。用 `-c core.quotePath=false` 或 `-z`。
- 子模块改了只推父仓 → 指针指向子模块里不存在的提交。
- push 被拒不查原因就 `--force` → 覆盖别人已推送的提交。
- 对已推送提交 `git commit --amend` → 同样改写历史；用户没明说就不做。
