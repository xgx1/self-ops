---
name: git-pull-upstream-latest
description: Use when 用户要求拉取上游仓库的最新分支并合并进当前分支（拉取上游最新分支、拉取上游最新、拉取上游更新、同步上游、合并上游最新、pull or merge upstream）。触发词：拉取上游最新分支、拉取上游、同步上游、合并上游最新。
---

# 拉取上游最新分支

用户说「拉取上游最新分支」时：把 `upstream` 远端的最新提交合进当前分支，汇报合进来什么、合并了多少提交。

上游 = 名为 `upstream` 的 remote（fork 标准口径）。没有 `upstream` 就停下问人，不擅自把 `origin` 当上游或自己加 remote。

## 铁律

1. **上游 = upstream remote**：`git remote` 里没有 `upstream` → 停，列出现有 remote，请用户指定或给上游地址。**不擅自用 origin 顶替**。
2. **先 fetch 再判断**：`git fetch upstream --prune` 之后以 `upstream/<分支>` 为准，不信本地陈旧引用。
3. **只 merge，不改写历史**：用 `git merge` 合进当前分支（能快进就快进），不 rebase、不 cherry-pick、不 amend；用户没说就不 push。
4. **冲突不裁决**：遇到合并冲突，记下冲突文件后 `git merge --abort` 回到干净态，按升级协议问用户选。不许 `--ours/--theirs` 一把梭，不许自己拼一版。
5. **脏工作区先停**：有未提交改动先问用户——先提交（`git-commit-all-to-remote`）/先收拾/还是知情后继续；不把半成品掺进合并。
6. **子模块指针冲突一样当冲突**：不自动选边，列出来问用户。
7. **上游没有同名分支就问人**：当前分支在 upstream 不存在时，说明当前分支名与 upstream 默认分支，问要合哪个。

## 步骤

### 1. 预检

```bash
git rev-parse --show-toplevel
git rev-parse --abbrev-ref HEAD
git status --short --branch
git remote -v
```

- detached HEAD / merge·rebase 进行中 → 停。
- 没有 `upstream` remote → **停下问用户**（附现有 remote 列表）。
- 工作区有改动 → 见铁律 5。

### 2. 拉取并确定上游分支

```bash
git fetch upstream --prune
git ls-remote --heads upstream <当前分支>      # 上游有没有同名分支
# 若没有同名分支，取上游默认分支：
git ls-remote --symref upstream HEAD | awk '/^ref:/ {print $2}'
```

- 有同名分支 → 用 `upstream/<当前分支>`。
- 没有 → 用上游默认分支（通常 main/master），**报告里写明用了哪个**；不确定该不该合或拿不到默认分支 → 问用户。
- 上游分支多个候选、判断不了 → 问用户。

### 3. 判断落后 / 领先

```bash
git rev-list --left-right --count HEAD...upstream/<up>
git log --oneline HEAD..upstream/<up> | head -20     # 将合入的上游提交
git log --oneline upstream/<up>..HEAD | head -20     # 本地领先的提交
```

- 落后 0 → 报「已是最新」，不合并，结束。
- 其余进入合并。

### 4. 合并

```bash
git merge --no-edit upstream/<up>
```

- 快进或自动合并成功 → 记下旧 HEAD 与新 HEAD，进入第 6 步。
- 冲突：`git -c core.quotePath=false diff --name-only --diff-filter=U` 拿冲突清单，`git merge --abort` 回合并前状态，按下面协议问用户。

### 5. 冲突升级协议（停下来问用户）

1. 一句话：仓库、当前分支、合的是 `upstream/<up>`、几个文件冲突、本地与上游各领先多少提交。
2. 每个冲突文件一行：路径 + 冲突类型 + 双方各自想干什么（看关键 hunk 与最近提交信息）。
3. 2–3 个可执行选项，例如：① 保留本地、暂不合并上游（维持现状）；② 用户手工解决后回来重跑；③ 某文件放弃本地取上游（需明确同意）。
4. **等用户选**，不替用户选。

### 6. 收尾核对

```bash
git log --oneline <旧 HEAD>..HEAD | head -20
git status --short                              # 应为空
git rev-parse HEAD
```

## 汇报

| 项 | 值 |
|---|---|
| 仓库 / 当前分支 | / |
| 上游 | `upstream/<up>` |
| 结果 | 已最新 / 快进合并 / 合并提交 |
| HEAD | `<旧 sha> → <新 sha>` |
| 合入提交 | N 个（列最近几条） |
| 冲突 | 无 / 已 abort，等用户决定 |
| 本地领先 | M 个（未推送） |

下一步建议：要把当前分支同步到自己的远端，走 `git-commit-all-to-remote`（本技能不自动推）。

## 常见坑

- 不 fetch 就信旧引用 → 漏掉上游新提交。
- 把 origin 当 upstream → 合错仓库。
- 冲突时留个半完成 merge 就走 → 后续 git 操作全踩雷（所以默认 abort）。
- 冲突状态下 `git add -A && git commit` → 把冲突标记提交进去。
- 上游历史重写造成大量分叉冲突：先用 `git merge-tree` 预演冲突文件数，把量级报给用户再决定；大规模 fork 同步见 `git-fork-sync-merge-checklist`。
