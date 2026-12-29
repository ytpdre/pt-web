#!/usr/bin/env python3
"""下载离线运行所需的资源包：AtomGit 主源 → gh-proxy → GitHub 直连，逐源回退并校验 SHA-256。"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import time
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
DATA = HERE / "data"
DATA.mkdir(exist_ok=True)
UA = "pt-web-offline/1.0"


def log(msg: str) -> None:
    print(f"[fetch] {msg}", flush=True)


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, target: pathlib.Path) -> None:
    tmp = target.with_suffix(target.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        got = 0
        last = 0.0
        while True:
            block = resp.read(1024 * 1024)
            if not block:
                break
            fh.write(block)
            got += len(block)
            now = time.time()
            if now - last > 2:
                last = now
                pct = f"{got * 100 // total}%" if total else f"{got // 1048576} MiB"
                log(f"  {target.name}: {pct}")
    tmp.replace(target)


def main() -> int:
    meta_path = HERE / "assets.json"
    if not meta_path.exists():
        log("assets.json 缺失，无法确定资产地址")
        return 1
    assets = json.loads(meta_path.read_text("utf-8"))

    failed: list[str] = []
    for key in ("pack", "program_gz", "loading"):
        meta = assets.get(key)
        if not meta:
            continue
        target = DATA / meta["name"]
        if target.exists() and (not meta.get("sha256") or sha256(target) == meta["sha256"]):
            log(f"{target.name} 已存在且校验通过，跳过")
            continue
        ok = False
        for src in meta.get("sources", []):
            try:
                log(f"下载 {target.name} <- {src.get('label') or src['url']}")
                download(src["url"], target)
                if meta.get("sha256") and sha256(target) != meta["sha256"]:
                    log("  校验失败，换下一个源")
                    target.unlink(missing_ok=True)
                    continue
                ok = True
                log(f"  ok {target.stat().st_size} B")
                break
            except Exception as exc:  # noqa: BLE001
                log(f"  失败: {exc}")
                target.unlink(missing_ok=True)
        if not ok:
            failed.append(key)

    if failed:
        log(f"以下资产全部源均失败：{failed}")
        return 2
    log("全部就绪，运行 python serve.py 后访问 http://127.0.0.1:8123/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
