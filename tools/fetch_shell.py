#!/usr/bin/env python3
"""抓取 bnb.mapleup.cn 站点壳与 API 快照。

输出：
  out/shell/<path>            站点壳原文件（保持上游路径结构，去掉 query）
  out/api/info.json           /api/cloud-assets/info
  out/api/manifest.json       /api/cloud-assets/manifest（含 sha256 锚点校验）
  out/api/presentation.json    /api/cloud-assets/presentation
  out/api/game.html           /api/cloud-assets/game（游戏主页面）
  out/api/loading.bin         加载遮罩图与字体的连续包（按 loadingIndex offset）
  out/shell-index.json        抓取清单：url / 状态 / 字节 / sha256 / content-type
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("UPSTREAM", "https://bnb.mapleup.cn").rstrip("/")
OUT = pathlib.Path("out")
SHELL = OUT / "shell"
API = OUT / "api"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MIRROR_UA = "pt-web-mirror/1.0 (+github actions)"

SEEDS = [
    "/",
    "/cloud-loading.css?v=loading-progress-r9",
    "/cloud-loading-menu.js?v=loading-progress-r9",
    "/cloud-loading-view.mjs?v=loading-progress-r9",
    "/cloud-cache.mjs?v=program-ui-v2",
    "/cloud-sw.mjs?v=bnb2-ws-v2-e09b30b42ca363cf-r125",
    "/cloud-reader.mjs",
]

ASSET_EXT = {
    ".css", ".js", ".mjs", ".webp", ".png", ".jpg", ".jpeg", ".svg",
    ".woff2", ".woff", ".json", ".ico", ".mp3", ".ogg",
}

REF_RE = re.compile(
    r"""(?:href|src)\s*=\s*["']([^"']+)["']"""
    r"""|(?:import|from)\s*\(?\s*["']([^"']+)["']"""
    r"""|["'](/(?:cloud-[\w\-.]+|web2-app/[\w\-.]+)[^"']*)["']"""
)

records: list[dict] = []
seen: set[str] = set()


def log(msg: str) -> None:
    print(f"[shell] {msg}", flush=True)


def release_tag() -> str:
    try:
        info = json.loads((API / "info.json").read_text("utf-8"))
        return "v-" + info["manifestSha256"][:8]
    except Exception:  # noqa: BLE001
        return ""


def fetch_loading_mirror(pin: str, total: int) -> bytes:
    """loading 图集整包镜像兜底：上游签名 URL 403 时改从已发布资产取。"""
    pin8 = pin[:8]
    tag = release_tag()
    urls: list[str] = []
    if tag:
        urls.append(
            f"https://github.com/ytpdre/pt-web/releases/download/{tag}/pt-web-loading-{pin8}.bin"
        )
        urls.append(
            f"https://atomgit.com/aztcd/pt-web/releases/download/{tag}/pt-web-loading-{pin8}.bin"
        )
    urls.extend(
        [
            "https://cdn.jsdelivr.net/gh/ytpdre/pt-web@packdata/loading.bin",
            "https://testingcf.jsdelivr.net/gh/ytpdre/pt-web@packdata/loading.bin",
            "https://ytpdre.github.io/pt-web/assets/api/loading.bin",
        ]
    )
    last: Exception | None = None
    for url in urls:
        for attempt in range(2):
            try:
                data, _, _ = http_get(url, timeout=180)
                if len(data) != total:
                    raise RuntimeError(f"长度 {len(data)} != {total}")
                if hashlib.sha256(data).hexdigest() != pin:
                    raise RuntimeError("sha256 不匹配")
                log(f"loading 兜底命中：{url}")
                return data
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(1.0 * (attempt + 1))
        log(f"  loading 兜底失败 {url}: {last}")
    raise RuntimeError(f"loading 兜底源全部失败: {last}")


def http_get(url: str, headers: dict | None = None, timeout: int = 60):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(), resp.status, dict(resp.headers)


def norm(path: str) -> str | None:
    """把引用规范成站点绝对路径；非同源/非静态资源返回 None。"""
    if not path or path.startswith(("http://", "https://", "//", "data:", "#", "mailto:")):
        return None
    if not path.startswith("/"):
        return None
    p = path.split("?", 1)[0].split("#", 1)[0]
    if not p or p == "/":
        return "/" if path == "/" else None
    if p.startswith("/api/"):
        return None
    if pathlib.Path(p).suffix.lower() not in ASSET_EXT:
        return None
    return p


def local_path(path: str) -> pathlib.Path:
    if path == "/":
        return SHELL / "index.html"
    return SHELL / path.lstrip("/")


def fetch_one(path_with_query: str, depth: int = 0) -> None:
    path = norm(path_with_query)
    if path is None or path in seen:
        return
    seen.add(path)
    url = BASE + path_with_query
    try:
        body, status, headers = http_get(url)
    except urllib.error.HTTPError as exc:
        log(f"HTTP {exc.code} {path}")
        records.append({"path": path, "url": url, "status": exc.code, "bytes": 0})
        return
    except Exception as exc:  # noqa: BLE001
        log(f"ERR {path}: {exc}")
        records.append({"path": path, "url": url, "status": 0, "error": str(exc)})
        return

    dest = local_path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    digest = hashlib.sha256(body).hexdigest()
    records.append(
        {
            "path": path,
            "url": url,
            "status": status,
            "bytes": len(body),
            "sha256": digest,
            "content_type": headers.get("Content-Type", ""),
        }
    )
    log(f"{status} {path} ({len(body)} B, {digest[:12]})")

    if pathlib.Path(path).suffix.lower() in {".css", ".js", ".mjs"} or path == "/":
        text = body.decode("utf-8", "replace")
        for match in REF_RE.finditer(text):
            ref = next((g for g in match.groups() if g), None)
            if ref:
                fetch_one(ref, depth + 1)


def fetch_api(name: str, headers: dict | None = None) -> bytes | None:
    url = f"{BASE}/api/cloud-assets/{name}"
    try:
        body, status, hdrs = http_get(url, headers=headers, timeout=90)
    except Exception as exc:  # noqa: BLE001
        log(f"API ERR {name}: {exc}")
        return None
    API.mkdir(parents=True, exist_ok=True)
    suffix = ".html" if name == "game" else ".json"
    dest = API / f"{name}{suffix}"
    dest.write_bytes(body)
    pin = hdrs.get("X-Bnb2-Asset-Pin") or hdrs.get("X-Bnb2-Pin") or ""
    records.append(
        {
            "api": name,
            "status": status,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "pin": pin,
            "content_type": hdrs.get("Content-Type", ""),
            "metrics": hdrs.get("X-Bnb2-Metrics-Sha256", ""),
        }
    )
    log(f"API {name}: {status} {len(body)} B pin={pin[:12]}")
    return body


def main() -> int:
    SHELL.mkdir(parents=True, exist_ok=True)
    API.mkdir(parents=True, exist_ok=True)

    for seed in SEEDS:
        fetch_one(seed)

    info_raw = fetch_api("info")
    manifest_raw = fetch_api("manifest")
    fetch_api("presentation")
    info = json.loads(info_raw) if info_raw else {}

    if manifest_raw and info.get("manifestSha256"):
        got = hashlib.sha256(manifest_raw).hexdigest()
        if got != info["manifestSha256"]:
            log(f"FATAL manifest sha 不匹配 got={got} want={info['manifestSha256']}")
            return 2
        log("manifest sha 与 info.manifestSha256 一致")

    # 游戏主页面需要 pin 头
    pin = info.get("manifestSha256", "")
    game = fetch_api("game", headers={"X-Bnb2-Asset-Pin": pin} if pin else None)
    if game and b"bnb2" not in game.lower() and b"app." not in game:
        log("warn: game.html 内容可疑，仍保留原样")

    # game.html 引用的样式/图标/字体等静态资源（脚本主程序由 Cache 提供，不镜像）
    if game:
        text = game.decode("utf-8", "replace")
        static: list[str] = []
        for match in REF_RE.finditer(text):
            ref = next((g for g in match.groups() if g), None)
            path = norm(ref) if ref else None
            if not path or path in static:
                continue
            if pathlib.Path(path).suffix.lower() in {".js", ".mjs", ".json", ".html"}:
                continue
            static.append(path)
        for path in sorted(static):
            fetch_one(path)
        log(f"game.html 静态样式资源 {len(static)} 个")

    # 加载遮罩资源：按 cloud-loading-view.mjs 的 loadingIndex 抓连续包
    view = local_path("/cloud-loading-view.mjs")
    if view.exists():
        text = view.read_text("utf-8", "replace")
        m = re.search(r"loadingIndex=(\[\[.*?\]\])", text, re.S)
        pin_m = re.search(r"loadingPin='([0-9a-f]{64})'", text)
        size_m = re.search(r"loadingSize=(\d+)", text)
        if m and pin_m and size_m:
            index = json.loads(m.group(1))
            total = int(size_m.group(1))
            lpin = pin_m.group(1)
            log(f"loadingIndex {len(index)} 段 / {total} B / pin {lpin[:12]}")
            try:
                buf = bytearray(total)
                src = None
                for path, start, size, digest in index:
                    last = None
                    for attempt in range(4):
                        if not src:
                            body, _, _ = http_get(
                                f"{BASE}/api/cloud-assets/loading-source?sha256={lpin}", timeout=60
                            )
                            src = json.loads(body)["url"]
                        try:
                            req = urllib.request.Request(
                                src,
                                headers={
                                    "Range": f"bytes={start}-{start + size - 1}",
                                    "User-Agent": MIRROR_UA,
                                    "Accept": "*/*",
                                    "Referer": f"{BASE}/",
                                },
                            )
                            with urllib.request.urlopen(req, timeout=180) as resp:
                                if resp.status != 206:
                                    raise RuntimeError(f"loading range status {resp.status}")
                                data = resp.read()
                            if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                                raise RuntimeError(f"loading 段校验失败 {path}")
                            buf[start:start + size] = data
                            last = None
                            break
                        except Exception as exc:  # noqa: BLE001
                            last = exc
                            src = None
                            log(f"  retry {path} ({attempt + 1}/4): {exc}")
                            time.sleep(1.5 * (attempt + 1))
                    if last is not None:
                        raise RuntimeError(f"{path} 段重试耗尽: {last}")
                (API / "loading.bin").write_bytes(bytes(buf))
                records.append(
                    {
                        "api": "loading.bin",
                        "bytes": total,
                        "sha256": hashlib.sha256(bytes(buf)).hexdigest(),
                        "segments": len(index),
                    }
                )
                log(f"loading.bin {total} B 完成（{len(index)} 段）")
            except Exception as exc:  # noqa: BLE001
                log(f"warn: loading 分段抓取失败，改走镜像兜底: {exc}")
                try:
                    data = fetch_loading_mirror(lpin, total)
                except Exception as exc2:  # noqa: BLE001
                    log(f"warn: loading 资源抓取失败（镜像页会回退到线上图）: {exc2}")
                else:
                    (API / "loading.bin").write_bytes(data)
                    records.append(
                        {
                            "api": "loading.bin",
                            "bytes": total,
                            "sha256": hashlib.sha256(data).hexdigest(),
                            "segments": len(index),
                            "source": "mirror",
                        }
                    )
                    log(f"loading.bin {total} B 完成（镜像兜底）")

    (OUT / "shell-index.json").write_text(
        json.dumps({"upstream": BASE, "records": records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    total = sum(r.get("bytes", 0) for r in records)
    log(f"完成：{len(records)} 个对象，共 {total} 字节")
    return 0


if __name__ == "__main__":
    sys.exit(main())
