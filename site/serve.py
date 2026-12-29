#!/usr/bin/env python3
"""pt-web 离线镜像本地服务器。

- 把 /api/cloud-assets/{source,program-source,loading-source} 指向本机 data/ 下的真实文件
- /data/* 支持 HTTP Range 206（上游云资源下载器必需）
- 其余路径按 www/ 静态托管，.mjs 返回 text/javascript
"""
from __future__ import annotations

import json
import mimetypes
import os
import pathlib
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
WWW = HERE / "www"
DATA = HERE / "data"
def _argv_port(default: int) -> int:
    for i, item in enumerate(sys.argv):
        if item in ("--port", "-p") and i + 1 < len(sys.argv):
            try:
                return int(sys.argv[i + 1])
            except ValueError:
                pass
        if item.startswith("--port="):
            try:
                return int(item.split("=", 1)[1])
            except ValueError:
                pass
    return default


PORT = _argv_port(int(os.environ.get("PORT", "8123")))
HOST = os.environ.get("HOST", "127.0.0.1")

MIME = {
    ".mjs": "text/javascript; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".bin": "application/octet-stream",
    ".gz": "application/gzip",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}

ASSETS = {}
try:
    ASSETS = json.loads((HERE / "assets.json").read_text("utf-8"))
except Exception:  # noqa: BLE001
    pass


def asset_file(key: str) -> pathlib.Path | None:
    meta = ASSETS.get(key) or {}
    name = meta.get("name") or ""
    candidate = DATA / name
    return candidate if name and candidate.exists() else None


class Handler(BaseHTTPRequestHandler):
    server_version = "pt-web-mirror"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # noqa: D102
        sys.stderr.write("[serve] " + fmt % args + "\n")

    # ---------- 工具 ----------
    def send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, text: str, status: int = 200) -> None:
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_path(self, path: pathlib.Path, ctype: str | None = None) -> None:
        size = path.stat().st_size
        rng = self.headers.get("Range")
        start, end, status = 0, size - 1, 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                    end = size - 1
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(end, size - 1)
                status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype or MIME.get(path.suffix.lower()) or "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                block = fh.read(min(262144, left))
                if not block:
                    break
                try:
                    self.wfile.write(block)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(block)

    # ---------- 路由 ----------
    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET(head_only=True)

    def do_GET(self, head_only: bool = False) -> None:  # noqa: N802
        raw = self.path.split("?", 1)[0]
        path = re.sub(r"/+", "/", "/" + raw.lstrip("/"))
        base = f"http://{self.headers.get('Host', f'{HOST}:{PORT}')}"

        if path.startswith("/api/cloud-assets/"):
            api = path[len("/api/cloud-assets/"):]
            mapping = {
                "source": ("pack", "资源包"),
                "program-source": ("program_gz", "程序 gz 包"),
                "loading-source": ("loading", "加载立绘包"),
            }
            if api in mapping:
                key, label = mapping[api]
                target = asset_file(key)
                if not target:
                    self.send_json({"error": f"{label} 尚未下载，请先运行 python fetch_assets.py"}, 503)
                    return
                self.send_json({"url": f"{base}/data/{target.name}"}, 200)
                return

        if path.startswith("/data/"):
            name = path[len("/data/"):]
            target = DATA / name
            if target.is_file():
                if head_only:
                    self.send_response(200)
                    self.send_header("Content-Length", str(target.stat().st_size))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                    return
                self.send_path(target)
            else:
                self.send_json({"error": f"data/{name} 不存在，请先运行 python fetch_assets.py"}, 404)
            return

        target = (WWW / path.lstrip("/")).resolve()
        if not str(target).startswith(str(WWW.resolve())):
            self.send_text("403", 403)
            return
        if target.is_dir():
            target = target / "index.html"
        if target.is_file():
            if head_only:
                self.send_response(200)
                self.send_header("Content-Length", str(target.stat().st_size))
                self.end_headers()
                return
            self.send_path(target)
        else:
            self.send_text(f"404 {path}", 404)


def main() -> int:
    if not WWW.exists():
        print("缺少 www/ 目录，请从 Release 下载完整 offline 包", file=sys.stderr)
        return 1
    missing = [k for k in ("pack", "program_gz") if not asset_file(k)]
    if missing:
        print(f"提示：{missing} 尚未下载，先运行 python fetch_assets.py（首次约 264 MiB）", flush=True)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"pt-web 离线镜像已启动： http://{HOST}:{PORT}/   （Ctrl+C 停止）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
