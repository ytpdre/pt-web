#!/usr/bin/env python3
"""Pages 直出站点自检：语法、标记、分片完整性、清单一致性。"""
from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys

DIST = pathlib.Path("out/dist/pages")
MUST_FILES = [
    "index.html",
    "pack-shim.js",
    "cloud-cache.mjs",
    "cloud-sw.mjs",
    "cloud-reader.mjs",
    "cloud-loading-view.mjs",
    "cloud-loading-menu.js",
    "cloud-loading.css",
    "assets/api/info.json",
    "assets/api/manifest.bin",
    "assets/api/game.html",
    "assets/api/source.json",
    "assets/api/program.json",
    "assets/api/presentation.json",
]
JS_FILES = ["pack-shim.js", "cloud-cache.mjs", "cloud-sw.mjs", "cloud-loading-view.mjs", "cloud-loading-menu.js"]
NEEDLES = {
    "cloud-cache.mjs": ["PATCH_ONLINE_V3", "__bnb2Fetch", "assets/api/", "manifest.bin"],
    "cloud-sw.mjs": ["SWB", "assets/api/game.html", "privatePath(vp)"],
    "cloud-loading-view.mjs": ["assets/api/loading.bin"],
}


def fail(msg: str) -> None:
    print(f"[check] FAIL {msg}", flush=True)
    raise SystemExit(1)


def main() -> int:
    if not DIST.is_dir():
        fail(f"缺少 {DIST}")
    for rel in MUST_FILES:
        if not (DIST / rel).is_file():
            fail(f"缺少文件 {rel}")

    for rel in JS_FILES:
        proc = subprocess.run(["node", "--check", str(DIST / rel)], capture_output=True, text=True)
        if proc.returncode != 0:
            fail(f"语法错误 {rel}: {proc.stderr.strip()[:200]}")
    print(f"[check] 语法 OK（{len(JS_FILES)} 个脚本）")

    for rel, needles in NEEDLES.items():
        text = (DIST / rel).read_text("utf-8")
        for needle in needles:
            if needle not in text:
                fail(f"{rel} 缺少标记 {needle}")
    print("[check] 在线化标记 OK")

    meta = json.loads((DIST / "assets/api/online.json").read_text("utf-8"))
    info = json.loads((DIST / "assets/api/info.json").read_text("utf-8"))
    if meta["manifestSha256"] != info.get("manifestSha256"):
        fail("manifestSha256 与 info 不一致")
    got = hashlib.sha256((DIST / "assets/api/manifest.bin").read_bytes()).hexdigest()
    if got != info.get("manifestSha256"):
        fail(f"manifest.bin sha256 不符 {got}")

    parts = meta["parts"]
    total = sum(p["n"] for p in parts)
    if total != meta["packBytes"]:
        fail(f"分片总长 {total} != packBytes {meta['packBytes']}")
    offset = 0
    for p in parts:
        if p["s"] != offset:
            fail(f"分片 {p['u']} offset 不连续：{p['s']} != {offset}")
        if p["n"] > 100 * 1024 * 1024:
            fail(f"分片 {p['u']} 超过 GitHub 100 MB 单文件限制")
        path = DIST / p["u"]
        if not path.is_file() or path.stat().st_size != p["n"]:
            fail(f"分片 {p['u']} 文件大小不符")
        offset += p["n"]

    prog = json.loads((DIST / "assets/api/program.json").read_text("utf-8"))
    if not (DIST / prog["url"]).is_file():
        fail(f"程序包缺失 {prog['url']}")

    biggest = max(f["bytes"] for f in meta["files"])
    if biggest > 100 * 1024 * 1024:
        fail(f"存在超过 100 MB 的文件：{biggest}")

    size = sum(f["bytes"] for f in meta["files"])
    print(f"[check] 资源包 {total} B / {len(parts)} 片；站点 {len(meta['files'])} 文件 / {size/1048576:.2f} MiB")
    print("[check] ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
