#!/usr/bin/env python3
"""构建产物：门户站（Pages）+ 离线运行包 + Release 资产。

依赖 out/shell、out/api（fetch_shell.py）与 out/data（fetch_pack.py）。
环境变量：TAG / GH_REPO / ATOMGIT_REPO / GH_PROXY
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import zipfile

ROOT = pathlib.Path(".")
SHELL = ROOT / "out/shell"
API = ROOT / "out/api"
DATA = ROOT / "out/data"
DIST = ROOT / "out/dist"
REL = ROOT / "out/release"
CACHE = ROOT / "out/cache"

TAG = os.environ.get("TAG", "dev")
GH_REPO = os.environ.get("GH_REPO", "ytpdre/pt-web")
ATOMGIT_REPO = os.environ.get("ATOMGIT_REPO", "aztcd/pt-web")
GH_PROXY = os.environ.get("GH_PROXY", "https://v6.gh-proxy.com")

API_NAMES = ("info", "manifest", "presentation", "game")


def log(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def copy_tree(src: pathlib.Path, dst: pathlib.Path) -> None:
    if not src.exists():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.rglob("*"):
        if item.is_dir():
            continue
        target = dst / item.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)


def main() -> int:
    build = json.loads((DATA / "build.json").read_text("utf-8"))
    info = json.loads((DATA / "info.json").read_text("utf-8"))
    manifest = json.loads((DATA / "manifest.json").read_text("utf-8"))
    pin = build["manifest_sha256"]
    pin8 = pin[:8]
    prog = build.get("program_sha", "")[:8] or "unknown"

    shell_records = json.loads((ROOT / "out/shell-index.json").read_text("utf-8"))["records"]
    lpin = next((r["sha256"] for r in shell_records if r.get("api") == "loading.bin"), "")
    metrics = next((r.get("metrics", "") for r in shell_records if r.get("api") == "game"), "")
    log(f"loading pin={lpin[:8] or '-'} metrics={metrics[:12] or '-'}")

    # ---------- 资产命名 ----------
    pack_name = f"pt-web-resources-{pin8}.bnbpack"
    prog_gz_name = f"pt-web-program-{prog}.mjs.gz"
    prog_app_name = f"pt-web-program-{prog}.mjs"
    shell_zip = f"pt-web-shell-{TAG}.zip"
    offline_zip = f"pt-web-offline-{TAG}.zip"

    # ---------- Release 资产 ----------
    REL.mkdir(parents=True, exist_ok=True)
    pack_path = REL / pack_name
    if not pack_path.exists() or pack_path.stat().st_size != build["pack_bytes"]:
        log(f"复制资源包 -> {pack_name} ({build['pack_bytes']} B)")
        shutil.copyfile(DATA / "pack.bin", pack_path)
    prog_gz = REL / prog_gz_name
    if (DATA / "program.gz").exists():
        shutil.copyfile(DATA / "program.gz", prog_gz)
    prog_app = REL / prog_app_name
    if build.get("app_file"):
        shutil.copyfile(DATA / build["app_file"], prog_app)

    gh_base = f"https://github.com/{GH_REPO}/releases/download/{TAG}"
    ag_base = f"https://atomgit.com/{ATOMGIT_REPO}/releases/download/{TAG}"

    def sources_for(name: str) -> list[dict]:
        return [
            {
                "id": "atomgit",
                "label": "AtomGit 主源（国内直连 · 主要调用）",
                "url": f"{ag_base}/{name}",
                "mirror": ATOMGIT_REPO,
            },
            {
                "id": "gh-proxy",
                "label": f"GitHub CDN 加速（{GH_PROXY.split('//')[-1]}）",
                "url": f"{GH_PROXY}/{gh_base}/{name}",
                "mirror": f"{GH_PROXY} → {GH_REPO}",
            },
            {
                "id": "github",
                "label": "GitHub Releases 直连",
                "url": f"{gh_base}/{name}",
                "mirror": GH_REPO,
            },
        ]

    # ---------- 门户站 ----------
    DIST.mkdir(parents=True, exist_ok=True)
    (DIST / ".nojekyll").write_text("", encoding="utf-8")

    # 原始站点壳归档（可按路径查看/下载）
    copy_tree(SHELL, DIST / "shell")

    # 清单与状态
    assets_dir = DIST / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    sections = manifest.get("sections", {})
    chunk_rows = [
        {
            "name": c.get("name", ""),
            "section": c.get("section", ""),
            "offset": c["offset"],
            "size": c["size"],
            "sha256": c["sha256"],
            "encoding": c.get("encoding", ""),
        }
        for c in manifest["chunks"]
    ]
    (assets_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema": manifest.get("schema"),
                "bytes": manifest["bytes"],
                "sha256": manifest["sha256"],
                "localIndexVersion": manifest.get("localIndexVersion"),
                "inventory": manifest.get("inventory"),
                "sections": sections,
                "chunks": chunk_rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (assets_dir / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    status = {
        "upstream": build["upstream"],
        "tag": TAG,
        "built_at": build["built_at"],
        "manifest_sha256": pin,
        "pack_bytes": build["pack_bytes"],
        "pack_sha256": build["pack_sha256"],
        "chunks": build["chunks"],
        "sections": sections,
        "program": build.get("program"),
        "program_bytes": build.get("programBytes"),
        "program_sha": build.get("program_sha"),
        "program_gz_bytes": build.get("program_gz_bytes"),
        "assets": {
            "pack": {"name": pack_name, "bytes": build["pack_bytes"], "sha256": build["pack_sha256"], "sources": sources_for(pack_name)},
            "program_gz": {"name": prog_gz_name, "bytes": build.get("program_gz_bytes"), "sha256": build.get("program_gz_sha"), "sources": sources_for(prog_gz_name)},
            "program": {"name": prog_app_name, "bytes": build.get("programBytes"), "sha256": build.get("program_sha"), "sources": sources_for(prog_app_name)},
            "shell": {"name": shell_zip, "sources": sources_for(shell_zip)},
            "offline": {"name": offline_zip, "sources": sources_for(offline_zip)},
        },
        "repos": {"github": GH_REPO, "atomgit": ATOMGIT_REPO},
        "toolchain": {
            "gh": "GitHub CLI",
            "atomgit_cli": "@hust-open-atom-club/atomgit-cli (ag-cli)",
            "atomgit_sdk": "pip install atomgit",
        },
    }
    (assets_dir / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"status.json 写出：{pin8} / {build['pack_bytes']} B / {build['chunks']} chunks")

    # ---------- 离线运行包 ----------
    offline = DIST / "offline"
    www = offline / "www"
    copy_tree(SHELL, www)
    (www / "api/cloud-assets").mkdir(parents=True, exist_ok=True)
    for name in API_NAMES:
        suffix = ".html" if name == "game" else ".json"
        src = API / f"{name}{suffix}"
        if src.exists():
            shutil.copyfile(src, www / "api/cloud-assets" / name)
    # 程序目录占位（由 SW 拦截，不需要真实文件）
    (www / "web2-app").mkdir(parents=True, exist_ok=True)
    (www / "web2-app" / ".gitkeep").write_text("", encoding="utf-8")

    # 静态源端点（在线根路径托管时使用，指向 Release 资产）
    def write_endpoint(name: str, payload: dict) -> None:
        (www / "api/cloud-assets" / name).write_text(json.dumps(payload), encoding="utf-8")

    write_endpoint("source", {"url": sources_for(pack_name)[0]["url"]})
    write_endpoint("program-source", {"url": sources_for(prog_gz_name)[0]["url"]})
    if lpin:
        write_endpoint("loading-source", {"url": f"{ag_base}/pt-web-loading-{lpin[:8]}.bin"})

    # 前端改造
    rc = subprocess.run(
        [sys.executable, "tools/patch_frontend.py", str(www), pin, metrics],
        check=False,
    )
    if rc.returncode != 0:
        log("FATAL 前端改造失败")
        return 3

    # 离线包资产索引（供 fetch_assets.py 多源回退）
    offline_assets = {
        "pack": {"name": pack_name, "bytes": build["pack_bytes"], "sha256": build["pack_sha256"],
                 "sources": sources_for(pack_name)},
        "program_gz": {"name": prog_gz_name, "bytes": build.get("program_gz_bytes"),
                       "sha256": build.get("program_gz_sha"), "sources": sources_for(prog_gz_name)},
    }
    if lpin:
        offline_assets["loading"] = {
            "name": f"pt-web-loading-{lpin[:8]}.bin",
            "bytes": (API / "loading.bin").stat().st_size if (API / "loading.bin").exists() else None,
            "sha256": lpin,
            "sources": sources_for(f"pt-web-loading-{lpin[:8]}.bin"),
        }
    (offline / "assets.json").write_text(
        json.dumps(offline_assets, ensure_ascii=False, indent=2), encoding="utf-8")

    # 启动脚本
    shutil.copyfile(ROOT / "site/serve.py", offline / "serve.py")
    (offline / "start.sh").write_text(
        "#!/usr/bin/env sh\nset -e\ncd \"$(dirname \"$0\")\"\n"
        "python3 fetch_assets.py || python fetch_assets.py\n"
        "python3 serve.py\n",
        encoding="utf-8",
    )
    (offline / "start.bat").write_text(
        "@echo off\r\ncd /d %~dp0\r\npython fetch_assets.py\r\npython serve.py\r\npause\r\n",
        encoding="utf-8",
    )
    shutil.copyfile(ROOT / "site/fetch_assets.py", offline / "fetch_assets.py")
    (offline / "README.md").write_text(
        "# pt-web 离线镜像运行包\n\n"
        "1. 装 Python 3.10+。\n"
        "2. 首次运行 `python fetch_assets.py`（从 AtomGit 主源下载资源包，失败自动切 GitHub 加速源），"
        "共约 264 MiB，只需一次。\n"
        "3. 运行 `python serve.py`，浏览器打开 `http://127.0.0.1:8123/`，点“进入游戏”。\n"
        "4. 之后完全离线可玩，资源已落在本机 `data/`，Service Worker 负责虚拟文件系统。\n\n"
        f"- 资源包 SHA-256：`{build['pack_sha256']}`\n"
        f"- 程序 SHA-256：`{build.get('program_sha', '')}`\n"
        f"- 上游：{build['upstream']}\n",
        encoding="utf-8",
    )

    # ---------- 打包 ----------
    CACHE.mkdir(parents=True, exist_ok=True)
    shell_zip_path = REL / shell_zip
    with zipfile.ZipFile(shell_zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in SHELL.rglob("*"):
            if item.is_file():
                zf.write(item, item.relative_to(SHELL))
    log(f"{shell_zip} {shell_zip_path.stat().st_size} B")

    offline_zip_path = REL / offline_zip
    skip = (offline / "data").resolve()
    with zipfile.ZipFile(offline_zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(offline.rglob("*")):
            if not item.is_file():
                continue
            if skip in item.resolve().parents or item.name.endswith((".bnbpack", ".bin", ".gz")):
                continue
            zf.write(item, item.relative_to(offline))
        zf.writestr("data/.gitkeep", "")
    log(f"{offline_zip} {offline_zip_path.stat().st_size} B")

    # loading 独立资产
    if (API / "loading.bin").exists():
        lpin = ""
        for rec in json.loads((ROOT / "out/shell-index.json").read_text("utf-8"))["records"]:
            if rec.get("api") == "loading.bin":
                lpin = rec["sha256"]
        target = REL / f"pt-web-loading-{lpin[:8]}.bin"
        shutil.copyfile(API / "loading.bin", target)
        log(f"{target.name} {target.stat().st_size} B")

    # ---------- 清单 ----------
    files = []
    for item in sorted(REL.iterdir()):
        if item.is_file():
            files.append({"name": item.name, "bytes": item.stat().st_size, "sha256": sha256_file(item)})
    (ROOT / "out/release-index.json").write_text(json.dumps(files, ensure_ascii=False, indent=2), encoding="utf-8")
    log("Release 资产：" + ", ".join(f"{f['name']}({f['bytes']})" for f in files))

    # 门户页（模板替换）
    template = (ROOT / "site/index.html").read_text("utf-8")
    (DIST / "index.html").write_text(template, encoding="utf-8")
    log("门户站构建完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
