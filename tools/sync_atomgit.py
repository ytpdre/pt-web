#!/usr/bin/env python3
"""把当前仓库源码同步到 AtomGit 镜像仓库（Contents API，逐文件，串行退避）。

仅同步源码与脚本，跳过构建产物目录。需要环境变量 ATOMGIT_TOKEN。
"""
from __future__ import annotations

import base64
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(".")
AG_REPO = os.environ.get("ATOMGIT_REPO", "aztcd/pt-web")
AG = os.environ.get("ATOMGIT_TOKEN", "")
BRANCH = os.environ.get("ATOMGIT_BRANCH", "master")
API = f"https://atomgit.com/api/v5/repos/{AG_REPO}/contents"
SKIP_DIRS = {"out", ".git", "__pycache__", "temp", "node_modules"}


def log(msg: str) -> None:
    print(f"[sync] {msg}", flush=True)


def api(url: str, method: str = "GET", payload: dict | None = None, tries: int = 4) -> tuple[int, bytes]:
    body = json.dumps(payload).encode() if payload is not None else None
    for attempt in range(tries):
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header("Authorization", f"Bearer {AG}")
        req.add_header("Accept", "application/json")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < tries:
                wait = 3 * (attempt + 1)
                log(f"{exc.code} 退避 {wait}s -> {url.rsplit('/', 1)[-1]}")
                time.sleep(wait)
                continue
            return exc.code, raw
        except Exception as exc:  # noqa: BLE001
            if attempt + 1 < tries:
                time.sleep(3 * (attempt + 1))
                continue
            return 0, str(exc).encode()
    return 0, b"exhausted"


def targets() -> list[pathlib.Path]:
    out = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        parts = path.relative_to(ROOT).parts
        if parts and parts[0] in SKIP_DIRS:
            continue
        if path.suffix in {".pyc", ".log"}:
            continue
        out.append(path)
    return out


def main() -> int:
    if not AG:
        log("缺少 ATOMGIT_TOKEN，跳过源码同步")
        return 0
    files = targets()
    log(f"待同步 {len(files)} 个文件 -> {AG_REPO}@{BRANCH}")
    changed = same = failed = 0
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        url = f"{API}/{urllib.parse.quote(rel)}"
        status, body = api(f"{url}?ref={BRANCH}")
        sha = None
        if status == 200:
            try:
                sha = json.loads(body).get("sha")
            except Exception:  # noqa: BLE001
                sha = None
        content = base64.b64encode(path.read_bytes()).decode()
        payload = {"message": f"sync: {rel}", "content": content, "branch": BRANCH}
        if sha:
            payload["sha"] = sha
        status, body = api(url, "PUT" if sha else "POST", payload)
        if status in (200, 201):
            changed += 1
            log(f"OK {rel}")
        elif status == 409:
            same += 1
        else:
            failed += 1
            log(f"FAIL {status} {rel} {body[:160]!r}")
        time.sleep(0.6)
    log(f"完成：写入 {changed}，冲突/跳过 {same}，失败 {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
