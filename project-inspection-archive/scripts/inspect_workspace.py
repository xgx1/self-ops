#!/usr/bin/env python3
"""DSH 工作区巡检脚本（纯只读，不修改文件或会话）。

巡检所有 DSH 注册工作区（或 --root）：近 N 天是否有文件/Git 提交/会话活动，
列出 Git 与本地 Git Server 状态、可归档的未归档会话候选（含摘要）、大文件。
用户说的「绘画」是「会话」的同音误写；本脚本不扫描图片目录。
会话归档走 project-park 技能的 scripts/dsh-sessions.mjs（活 RPC，可逆）。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import select
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime
from pathlib import Path


SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "target", "build", "dist",
    ".next", ".nuxt", ".svelte-kit", ".cache", "__pycache__", ".venv", "venv",
    ".gradle", ".idea", ".vscode", "out", "DerivedDataCache", "Intermediate",
    "Saved", "Binaries", ".dart_tool", ".nuget", ".cxx", "Library",
    "CMakeFiles", "ArchivedBuilds", "coverage", "obj", ".dsh",
}
# 目录名包含通配符的跳过规则（gnu find -name 语法）。
FIND_SKIP_PATTERNS = [
    "node_modules", "target", "build", "dist", "out", "Library", "DerivedDataCache",
    "Intermediate", "Saved", "Binaries", "obj", "__pycache__", "CMakeFiles",
    "ArchivedBuilds", "coverage", "*.git", "build-*", "cmake-build-*", ".dsh",
]
DEFAULT_GITSERVER = os.environ.get("DSH_GITSERVER_ROOT") or "/mnt/Storage/gitserver"


def fmt_ts(ts: float | None) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def fmt_size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{n} B"


def dsh_home() -> Path:
    return Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh")


def load_workspaces(home: Path) -> tuple[list[dict], set[str], set[str], dict[str, dict]]:
    registry_path = home / "storages" / "workspace.json"
    if not registry_path.exists():
        return [], set(), set(), {}
    try:
        doc = json.loads(registry_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"警告：无法读取 {registry_path}: {exc}", file=sys.stderr)
        return [], set(), set(), {}
    archived = set(doc.get("global", {}).get("archivedSessionIds", []))
    pinned = set(doc.get("global", {}).get("pinnedSessionIds", []))
    workspaces = []
    for wid, item in doc.get("tables", {}).get("workspaces", {}).items():
        workspaces.append({
            "id": wid,
            "title": item.get("title") or Path(item.get("path", "")).name,
            "path": item.get("path", ""),
            "session_ids": list(item.get("sessionIds", [])),
        })
    sessions = load_session_metadata(home)
    return workspaces, archived, pinned, sessions


def load_session_metadata(home: Path) -> dict[str, dict]:
    meta: dict[str, dict] = {}
    cache = home / "storages" / "session_projcache.json"
    if cache.exists():
        try:
            rows = json.loads(cache.read_text(encoding="utf-8")).get("tables", {}).get("sessions", {})
            for sid, rec in rows.items():
                r = rec.get("rows", {})
                title = ((r.get("title") or {}).get("val") or "").strip()
                last_ms = ((r.get("sessionListMetadata") or {}).get("val") or {}).get("lastPromptAt")
                created_ms = (rec.get("identity") or {}).get("createdAt")
                meta[sid] = {"title": title, "last": (last_ms or created_ms or 0) / 1000 or None}
        except Exception as exc:
            print(f"警告：无法读取会话缓存 {cache}: {exc}", file=sys.stderr)
    # 会话文件 mtime 是未进缓存的老会话的可靠活动时间。
    sessions_root = home / "sessions"
    if sessions_root.exists():
        for zone in sessions_root.iterdir():
            if not zone.is_dir():
                continue
            try:
                for sdir in zone.iterdir():
                    if not sdir.is_dir() or not sdir.name.startswith("session-"):
                        continue
                    sid = sdir.name[len("session-"):]
                    latest = 0.0
                    for child in sdir.iterdir():
                        try:
                            latest = max(latest, child.stat().st_mtime)
                        except OSError:
                            pass
                    if latest:
                        entry = meta.setdefault(sid, {"title": "", "last": None})
                        entry["last"] = max(entry.get("last") or 0, latest)
            except OSError:
                continue
    return meta


def merge_db_session_times(home: Path, meta: dict[str, dict], warnings: list[str]) -> None:
    """优先用 sessions.db 的最后事件时间覆盖文件 mtime（老会话目录可能已清）。"""
    helper = Path(__file__).with_name("session_index.mjs")
    if not helper.exists():
        return
    env = dict(os.environ, DSH_HOME=str(home))
    try:
        proc = subprocess.run(["node", str(helper)], capture_output=True, text=True,
                              timeout=30, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        warnings.append(f"会话索引读取失败，已回退到会话文件 mtime：{exc}")
        return
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
        warnings.append(f"会话索引读取失败，已回退到会话文件 mtime：{tail}")
        return
    try:
        rows = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        warnings.append(f"会话索引返回非 JSON：{exc}")
        return
    for row in rows:
        sid = row.get("id")
        last_ms = row.get("lastTime") or row.get("createdAt") or 0
        if not sid or not last_ms:
            continue
        entry = meta.setdefault(sid, {"title": "", "last": None})
        entry["last"] = max(entry.get("last") or 0, last_ms / 1000)


def session_details(home: Path, ids: list[str], warnings: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    helper = Path(__file__).with_name("session_index.mjs")
    if not helper.exists():
        warnings.append("缺少 session_index.mjs，无法读取会话摘要")
        return {}
    env = dict(os.environ, DSH_HOME=str(home))
    try:
        proc = subprocess.run(
            ["node", str(helper), "--details"],
            input=json.dumps(ids), capture_output=True, text=True,
            timeout=60, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        warnings.append(f"会话摘要读取失败：{exc}")
        return {}
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
        warnings.append(f"会话摘要读取失败：{tail}")
        return {}
    try:
        rows = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        warnings.append(f"会话摘要返回非 JSON：{exc}")
        return {}
    return {row["id"]: row for row in rows if row.get("id")}

def default_workspaces(home: Path, workspaces: list[dict], roots: list[str] | None) -> list[dict]:
    if roots:
        out = []
        by_path = {str(Path(w["path"]).resolve()): w for w in workspaces if w.get("path")}
        for raw in roots:
            p = Path(raw).expanduser().resolve()
            if p in (home, Path("/tmp"), Path("/")):
                continue
            if str(p) in by_path:
                out.append(by_path[str(p)])
            else:
                out.append({"id": f"root:{p}", "title": p.name, "path": str(p), "session_ids": []})
        return out

    out = []
    seen = set()
    for w in workspaces:
        if not w.get("path"):
            continue
        p = Path(w["path"])
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        if rp in (home.resolve(), Path("/tmp").resolve(), Path("/").resolve()):
            continue
        try:
            rp.relative_to((home / ".dsh").resolve())
            continue
        except ValueError:
            pass
        if not rp.is_dir() or str(rp) in seen:
            continue
        seen.add(str(rp))
        out.append(w)
    if not out:
        cwd = Path.cwd()
        out.append({"id": f"root:{cwd}", "title": cwd.name, "path": str(cwd), "session_ids": []})
    return out


def find_git_repos(root: Path, max_depth: int = 2) -> list[Path]:
    repos: list[Path] = []
    stack = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        if (current / ".git").exists():
            repos.append(current)
        if depth >= max_depth:
            continue
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            if entry.name in SKIP_DIRS or entry.name.startswith(".") and entry.name != ".github":
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append((Path(entry.path), depth + 1))
            except OSError:
                pass
    return sorted(set(repos))


def run_git(repo: Path, args: list[str], timeout: float = 8) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    return subprocess.run(
        ["git", "-c", "color.ui=false", "-C", str(repo), *args],
        capture_output=True, text=True, timeout=timeout, env=env,
    )


def parse_remotes(repo: Path) -> list[dict]:
    proc = run_git(repo, ["remote", "-v"], timeout=5)
    if proc.returncode != 0:
        return []
    by_name: dict[str, dict] = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name, url = parts[0], parts[1]
        item = by_name.setdefault(name, {"name": name, "url": url})
        if "(fetch)" in line:
            item["url"] = url
        elif "(push)" in line:
            item["push_url"] = url
    return list(by_name.values())


def local_path_from_remote(url: str) -> Path | None:
    if url.startswith("file://"):
        return Path(urllib.parse.unquote(url[len("file://"):])).expanduser()
    if "://" in url or re.match(r"^[^/]+@[^:]+:", url):
        return None
    if url.startswith("~"):
        return Path(url).expanduser()
    if url.startswith("/"):
        return Path(url)
    return None


def ref_map(repo: Path, timeout: float = 5.0) -> tuple[dict[str, str], str | None]:
    proc = run_git(repo, ["for-each-ref", "--format=%(refname)%00%(objectname)",
                          "refs/heads", "refs/tags"], timeout=timeout)
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        return {}, (lines[-1] if lines else f"exit {proc.returncode}")
    refs: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "\x00" in line:
            ref, sha = line.split("\x00", 1)
            refs[ref] = sha
    return refs, None


def gitserver_info(repo: Path, remotes: list[dict], gitserver_root: Path) -> dict:
    info = {"root": str(gitserver_root), "bare": None, "connected": False,
            "exists": False, "unpushed_branches": [], "unpushed_tags": [],
            "error": None, "is_server_root": False}
    try:
        if repo.resolve() == gitserver_root.resolve():
            info["is_server_root"] = True
            return info
    except OSError:
        pass
    root = gitserver_root.expanduser()
    bare: Path | None = None
    connected = False
    for remote in remotes:
        candidate = local_path_from_remote(remote.get("url") or "")
        if candidate is None:
            continue
        try:
            candidate = candidate.resolve()
            candidate.relative_to(root.resolve())
        except (OSError, ValueError):
            continue
        bare = candidate
        connected = True
        info["remote_name"] = remote["name"]
        break
    if bare is None:
        by_name = root / f"{repo.name}.git"
        if by_name.exists():
            bare = by_name
    if bare is None or not bare.exists():
        return info
    info["bare"] = str(bare)
    info["exists"] = True
    info["connected"] = connected
    bare_refs, err = ref_map(bare, timeout=5)
    if err:
        info["error"] = err
        return info
    local_refs, err = ref_map(repo, timeout=5)
    if err:
        info["error"] = err
        return info
    heads = {k[len("refs/heads/"):]: v for k, v in local_refs.items() if k.startswith("refs/heads/")}
    tags = {k[len("refs/tags/"):]: v for k, v in local_refs.items() if k.startswith("refs/tags/")}
    for name, sha in sorted(heads.items()):
        if bare_refs.get(f"refs/heads/{name}") != sha:
            info["unpushed_branches"].append(name)
    for name, sha in sorted(tags.items()):
        if bare_refs.get(f"refs/tags/{name}") != sha:
            info["unpushed_tags"].append(name)
    return info


def git_info(repo: Path, gitserver_root: Path, status_timeout: float = 3.0) -> dict:
    info = {"path": str(repo), "error": None, "branch": "", "upstream": None,
            "ahead": 0, "behind": 0, "dirty": None, "untracked": None,
            "status_timeout": False, "status_error": None,
            "last_commit": None, "last_subject": "", "stashes": 0,
            "remotes": [], "gitserver": None}
    try:
        log = run_git(repo, ["log", "-1", "--format=%ct%x09%h%x09%s"], timeout=5)
        if log.returncode == 0 and log.stdout.strip():
            parts = log.stdout.strip().split("\t", 2)
            info["last_commit"] = float(parts[0]) if parts and parts[0] else None
            info["last_subject"] = parts[2] if len(parts) > 2 else ""
        branch = run_git(repo, ["symbolic-ref", "--short", "HEAD"], timeout=5)
        if branch.returncode == 0 and branch.stdout.strip():
            info["branch"] = branch.stdout.strip()
        else:
            head = run_git(repo, ["rev-parse", "--short", "HEAD"], timeout=5)
            sha = head.stdout.strip() if head.returncode == 0 else ""
            info["branch"] = f"(detached {sha})" if sha else ""
        up = run_git(repo, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], timeout=5)
        if up.returncode == 0 and up.stdout.strip():
            info["upstream"] = up.stdout.strip()
            counts = run_git(repo, ["rev-list", "--left-right", "--count", "HEAD...@{u}"], timeout=5)
            if counts.returncode == 0:
                parts = counts.stdout.split()
                if len(parts) == 2:
                    info["ahead"], info["behind"] = int(parts[0]), int(parts[1])
        try:
            status = run_git(repo, ["status", "--porcelain=v1", "--untracked-files=normal"],
                             timeout=status_timeout)
            if status.returncode == 0:
                lines = [line for line in status.stdout.splitlines() if line]
                info["dirty"] = len(lines)
                info["untracked"] = sum(1 for line in lines if line.startswith("?? "))
            else:
                err_lines = (status.stderr or status.stdout).strip().splitlines()
                info["status_error"] = err_lines[-1] if err_lines else f"exit {status.returncode}"
        except subprocess.TimeoutExpired:
            info["status_timeout"] = True
        stash = run_git(repo, ["stash", "list"], timeout=5)
        if stash.returncode == 0:
            info["stashes"] = len([line for line in stash.stdout.splitlines() if line.strip()])
        info["remotes"] = parse_remotes(repo)
        info["gitserver"] = gitserver_info(repo, info["remotes"], gitserver_root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        info["error"] = str(exc)
    return info


def scan_workspace(root: Path, cutoff: float, large_bytes: int, timeout_s: float = 10.0) -> dict:
    """用 GNU find 流式扫描；大目录超时即止并返回已看到的部分结果。"""
    names: list[str] = []
    for pattern in FIND_SKIP_PATTERNS:
        if names:
            names.append("-o")
        names.extend(["-name", pattern])
    cmd = ["find", str(root), "(", "-type", "d", "(", "-name", ".*",
           "!", "-name", ".github", "-o", *names, ")",
           "-prune", ")", "-o", "(", "-type", "f", "-printf", "%T@ %s %p\\0", ")"]
    latest = 0.0
    large: list[dict] = []
    files = 0
    truncated = False
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
    deadline = time.monotonic() + timeout_s
    buf = b""

    def consume(record: bytes) -> None:
        nonlocal latest, files
        try:
            mt_s, size_s, raw_path = record.split(b" ", 2)
            mtime = float(mt_s)
            size = int(size_s)
        except ValueError:
            return
        files += 1
        if mtime > latest:
            latest = mtime
        if size >= large_bytes:
            large.append({"path": os.fsdecode(raw_path), "size": size, "mtime": mtime})

    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                truncated = True
                break
            ready, _, _ = select.select([proc.stdout], [], [], min(remaining, 0.5))
            if not ready:
                if proc.poll() is not None:
                    chunk = proc.stdout.read() or b""
                    if not chunk:
                        break
                else:
                    continue
            else:
                chunk = os.read(proc.stdout.fileno(), 1 << 20)
                if not chunk:
                    break
            buf += chunk
            while b"\0" in buf:
                record, buf = buf.split(b"\0", 1)
                if record:
                    consume(record)
    finally:
        if truncated:
            proc.kill()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    large.sort(key=lambda x: x["size"], reverse=True)
    return {"latest_file": latest or None, "file_count": files, "large_files": large,
            "truncated": truncated}


def shorten(text: str, max_len: int) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def git_flags(g: dict) -> list[str]:
    flags: list[str] = []
    if g.get("error"):
        flags.append(f"检查失败：{g['error']}")
        return flags
    if g.get("status_timeout"):
        flags.append("git status 超时（大仓库，未能确认未提交文件）")
    elif g.get("status_error"):
        flags.append(f"git status 失败：{g['status_error']}")
    elif g.get("dirty"):
        flags.append(f"未提交 {g['dirty']} 项（未跟踪 {g['untracked']}）")
    if g.get("ahead"):
        flags.append(f"领先远端 {g['ahead']} 提交")
    if g.get("behind"):
        flags.append(f"落后远端 {g['behind']} 提交")
    if not g.get("upstream") and g.get("branch"):
        flags.append("无上游跟踪分支")
    if g.get("stashes"):
        flags.append(f"stash {g['stashes']} 条")
    gs = g.get("gitserver") or {}
    if not gs.get("is_server_root"):
        if not gs.get("exists"):
            flags.append("本地 Git Server 无对应裸库")
        else:
            if not gs.get("connected"):
                flags.append(f"本地 Git Server 有裸库但未接 remote：{gs.get('bare')}")
            if gs.get("error"):
                flags.append(f"本地 Git Server 比对失败：{gs['error']}")
            else:
                ub = len(gs.get("unpushed_branches") or [])
                ut = len(gs.get("unpushed_tags") or [])
                if ub or ut:
                    flags.append(f"本地 Git Server 未同步（{ub} 分支/{ut} tag）")
    return flags


def collect(args: argparse.Namespace) -> dict:
    home = dsh_home()
    now = time.time()
    cutoff = now - args.days * 86400
    loaded_workspaces, archived, pinned, session_meta = load_workspaces(home)
    warnings: list[str] = []
    merge_db_session_times(home, session_meta, warnings)
    workspaces = default_workspaces(home, loaded_workspaces, args.root)
    current_session = os.environ.get("DSH_SESSION_ID", "")
    gitserver_root = Path(args.gitserver).expanduser()
    large_bytes = int(args.large_mb * 1024 * 1024)

    result: dict = {
        "generated_at": fmt_ts(now), "days": args.days, "cutoff": cutoff,
        "current_session": current_session, "gitserver_root": str(gitserver_root),
        "workspaces": [], "git": [], "archive_candidates": [],
        "large_files": [], "warnings": warnings,
    }

    entries: list[tuple[dict, Path]] = []
    for w in workspaces:
        root = Path(w["path"])
        if not root.is_dir():
            warnings.append(f"工作区不存在：{root}")
            continue
        try:
            rp = root.resolve()
        except OSError:
            rp = root
        entries.append((w, rp))

    def scan_one(entry: tuple[dict, Path]) -> tuple[dict, list[Path]]:
        _, rp = entry
        scan = scan_workspace(rp, cutoff, large_bytes, timeout_s=args.scan_timeout)
        return scan, find_git_repos(rp)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        scans = list(pool.map(scan_one, entries))

    repo_paths: list[Path] = []
    seen_repo_keys: set[str] = set()
    workspace_repos: list[list[Path]] = []
    for _, repos in scans:
        workspace_repos.append(repos)
        for repo in repos:
            try:
                key = str(repo.resolve())
            except OSError:
                key = str(repo)
            if key not in seen_repo_keys:
                seen_repo_keys.add(key)
                repo_paths.append(repo)

    def git_one(repo: Path) -> dict:
        return git_info(repo, gitserver_root, status_timeout=args.git_status_timeout)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(args.jobs, 8))) as pool:
        git_list = list(pool.map(git_one, repo_paths))
    git_by_key: dict[str, dict] = {}
    for g in git_list:
        try:
            key = str(Path(g["path"]).resolve())
        except OSError:
            key = g["path"]
        git_by_key[key] = g

    seen_large: set[str] = set()
    candidates: list[dict] = []
    candidate_ids: set[str] = set()

    for idx, (w, rp) in enumerate(entries):
        scan = scans[idx][0]
        root_git = None
        for repo in workspace_repos[idx]:
            try:
                key = str(repo.resolve())
            except OSError:
                key = str(repo)
            gi = git_by_key.get(key)
            if gi is not None and key == str(rp):
                root_git = gi
        if root_git is None and (rp / ".git").exists():
            try:
                key = str(rp.resolve())
            except OSError:
                key = str(rp)
            root_git = git_by_key.get(key)

        session_ids = list(w.get("session_ids", []))
        unarchived_ids = [s for s in session_ids if s not in archived]
        session_latest = None
        ws_candidates: list[dict] = []
        for sid in session_ids:
            entry = session_meta.get(sid, {})
            last = entry.get("last")
            if last:
                session_latest = max(session_latest or 0, last)
            if sid in archived or sid == current_session:
                continue
            if last and last < cutoff:
                ws_candidates.append({
                    "id": sid,
                    "title": entry.get("title") or "",
                    "last": last,
                    "age_days": round((now - last) / 86400, 1),
                    "workspace_id": w["id"],
                    "workspace_title": w["title"],
                    "workspace_path": str(rp),
                    "pinned": sid in pinned,
                })

        commit_latest = root_git.get("last_commit") if root_git and not root_git.get("error") else None
        latest_any = max([x for x in (scan["latest_file"], commit_latest, session_latest) if x] or [0])
        active = bool(latest_any and latest_any >= cutoff)
        unarchived_ids = [s for s in unarchived_ids if s != current_session]

        if not active:
            listed = {c["id"] for c in ws_candidates}
            for sid in unarchived_ids:
                if sid in listed:
                    continue
                entry = session_meta.get(sid, {})
                last = entry.get("last")
                ws_candidates.append({
                    "id": sid,
                    "title": entry.get("title") or "",
                    "last": last,
                    "age_days": round((now - last) / 86400, 1) if last else None,
                    "workspace_id": w["id"],
                    "workspace_title": w["title"],
                    "workspace_path": str(rp),
                    "pinned": sid in pinned,
                })

        ws_candidates.sort(key=lambda x: (x["last"] is None, x["last"] or 0))
        for item in ws_candidates:
            candidate_ids.add(item["id"])
        candidates.extend(ws_candidates)

        result["workspaces"].append({
            "id": w["id"], "title": w["title"], "path": str(rp),
            "latest_file": scan["latest_file"], "latest_commit": commit_latest,
            "latest_session": session_latest, "last_activity": latest_any or None,
            "active": active, "file_count": scan["file_count"],
            "scan_truncated": scan["truncated"],
            "sessions_total": len(session_ids), "sessions_unarchived": len(unarchived_ids),
            "stale_candidates": len(ws_candidates),
            "unarchived_session_ids": unarchived_ids,
            "root_git": root_git,
        })

        for lf in scan["large_files"]:
            if lf["path"] in seen_large:
                continue
            seen_large.add(lf["path"])
            result["large_files"].append(lf)

    details = session_details(home, sorted(candidate_ids), warnings)
    for item in candidates:
        d = details.get(item["id"], {})
        if not item["title"]:
            item["title"] = d.get("title") or ""
        item["first_prompt"] = d.get("firstPrompt") or ""
        item["last_assistant"] = d.get("lastAssistant") or ""
        item["event_count"] = d.get("eventCount", 0)
        item["has_user_prompt"] = bool(d.get("hasUserPrompt"))
        item["has_assistant_reply"] = bool(d.get("hasAssistantReply"))
        auto = (
            not item.get("pinned")
            and item["event_count"] <= 50
            and (not item["has_user_prompt"] or not item["has_assistant_reply"])
        )
        item["archive_hint"] = "auto" if auto else "confirm"

    candidates.sort(key=lambda x: (x["last"] is None, x["last"] or 0))
    result["archive_candidates"] = candidates
    result["large_files"].sort(key=lambda x: x["size"], reverse=True)
    result["git"] = sorted(git_list, key=lambda x: x["path"])
    return result


def render_markdown(data: dict, limit: int, large_mb: float) -> str:
    lines: list[str] = []
    total = len(data["workspaces"])
    active = [w for w in data["workspaces"] if w["active"]]
    dormant = [w for w in data["workspaces"] if not w["active"]]
    lines.append(f"# 项目巡检报告（近 {data['days']:g} 天）")
    lines.append(f"生成时间：{data['generated_at']} | 工作区：{total}（活跃 {len(active)}，沉寂 {len(dormant)}）")
    if data.get("current_session"):
        lines.append(f"当前会话：{data['current_session']}（已从归档候选中排除）")
    lines.append("")

    lines.append("## 活跃工作区")
    if active:
        for w in sorted(active, key=lambda x: x["last_activity"] or 0, reverse=True):
            extra = "；文件扫描超时（部分结果）" if w.get("scan_truncated") else ""
            lines.append(f"- **{w['title']}** ({w['path']})")
            lines.append(f"  最近变动 {fmt_ts(w['latest_file'])} | 最近提交 {fmt_ts(w['latest_commit'])} | "
                         f"最近会话 {fmt_ts(w['latest_session'])} | 会话未归档/总 {w['sessions_unarchived']}/{w['sessions_total']}{extra}")
    else:
        lines.append("- 无")
    lines.append("")

    lines.append(f"## {data['days']:g} 天无变动工作区（建议询问是否归档）")
    if dormant:
        for w in sorted(dormant, key=lambda x: x["last_activity"] or 0, reverse=True):
            extra = "；文件扫描超时（部分结果）" if w.get("scan_truncated") else ""
            lines.append(f"- **{w['title']}** ({w['path']})：最近活动 {fmt_ts(w['last_activity'])}，"
                         f"会话未归档/总 {w['sessions_unarchived']}/{w['sessions_total']}{extra}")
    else:
        lines.append("- 无")
    lines.append("")

    lines.append("## Git / Git Server 检查")
    attention = []
    clean = 0
    for g in data["git"]:
        if git_flags(g):
            attention.append(g)
        else:
            clean += 1
    if attention:
        for g in attention:
            flags = git_flags(g)
            lines.append(f"- {g['path']} [{g.get('branch') or '?'}]：{'；'.join(flags)}"
                         f"；最近提交 {fmt_ts(g.get('last_commit'))} {shorten(g.get('last_subject') or '', 60)}")
    else:
        lines.append("- 无需关注项")
    lines.append(f"（共检查 {len(data['git'])} 个仓库，干净 {clean} 个）")
    lines.append("")

    candidates = data["archive_candidates"]
    lines.append(f"## 未归档会话（{data['days']:g} 天无活动候选，共 {len(candidates)} 个）")
    if not candidates:
        lines.append("- 无")
    else:
        lines.append("归档前请确认：标记「可直接归档候选」= 未置顶、事件少且无用户提问或助手回复（仍需用 project-park 的 dsh-sessions.mjs 复核 running）；其余先核对是否已完成。")
        by_ws: dict[str, list] = {}
        for c in candidates:
            by_ws.setdefault(c["workspace_title"], []).append(c)
        per_ws = max(limit, 10)
        for title, items in sorted(by_ws.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            lines.append(f"- **{title}** ({items[0]['workspace_path']})：{len(items)} 个")
            for c in items[:per_ws]:
                when = fmt_ts(c["last"]) if c.get("last") else "时间未知"
                age = f"（{c['age_days']} 天）" if c.get("age_days") is not None else ""
                hint = "可直接归档候选" if c.get("archive_hint") == "auto" else "需确认"
                if c.get("pinned"):
                    hint = "已置顶，不自动归档"
                title_text = shorten(c.get("title") or "", 60) or "(无标题)"
                summary = []
                first = shorten(c.get("first_prompt") or "", 80)
                last = shorten(c.get("last_assistant") or "", 80)
                if first:
                    summary.append(f"首问：{first}")
                if last:
                    summary.append(f"末答：{last}")
                if not summary:
                    summary.append("（无对话摘录）")
                lines.append(f"  - `{c['id']}` {when}{age} [{hint}] {title_text} — {'；'.join(summary)}")
            if len(items) > per_ws:
                lines.append(f"  - …其余 {len(items) - per_ws} 个（--json 可见全部）")
    lines.append("")

    lines.append(f"## 大文件（≥ {large_mb:g} MiB，共 {len(data['large_files'])} 个）")
    if data["large_files"]:
        shown = data["large_files"][:max(limit, 20)]
        for lf in shown:
            lines.append(f"- {fmt_size(lf['size'])} {fmt_ts(lf['mtime'])} {lf['path']}")
        if len(data["large_files"]) > len(shown):
            lines.append(f"- …其余 {len(data['large_files']) - len(shown)} 个（--json 可见全部）")
        lines.append("- 处理：确认用途后，工程素材走 Git LFS（>50 MiB 非 LFS 会被 gitserver pre-receive 拒收）；安装包/录像/原始资产默认传百度网盘；不确定先问用户。")
    else:
        lines.append("- 无")
    lines.append("")
    if data["warnings"]:
        lines.append("## 警告")
        for warning in data["warnings"]:
            lines.append(f"- {warning}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=float, default=20, help="活跃窗口天数（默认 20）")
    parser.add_argument("--large-mb", type=float, default=50, help="大文件阈值 MiB（默认 50）")
    parser.add_argument("--limit", type=int, default=12, help="每类展示条数（默认 12）")
    parser.add_argument("--root", action="append", help="只巡检指定目录，可重复")
    parser.add_argument("--scan-timeout", type=float, default=10, help="每个工作区文件扫描超时秒数（默认 10）")
    parser.add_argument("--jobs", type=int, default=6, help="并行扫描/检查仓库数（默认 6）")
    parser.add_argument("--git-status-timeout", type=float, default=3, help="每个仓库 git status 超时秒数（默认 3）")
    parser.add_argument("--gitserver", default=DEFAULT_GITSERVER, help="本地 Git Server 裸库根目录")
    parser.add_argument("--json", action="store_true", help="输出 JSON 而不是 Markdown")
    args = parser.parse_args()

    data = collect(args)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(data, args.limit, args.large_mb))
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    raise SystemExit(main())
