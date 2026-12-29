#!/usr/bin/env python3
"""发布 Release 资产到 GitHub（gh CLI 或 REST）与 AtomGit（API v5 + OBS upload_url）。

环境变量：
  GH_TOKEN        GitHub token（contents:write）
  ATOMGIT_TOKEN   AtomGit token
  TAG             发布 tag
  GH_REPO / ATOMGIT_REPO
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

REL = pathlib.Path("out/release")
GH_REPO = os.environ.get("GH_REPO", "ytpdre/pt-web")
AG_REPO = os.environ.get("ATOMGIT_REPO", "aztcd/pt-web")
TAG = os.environ.get("TAG", "")
GH = os.environ.get("GH_TOKEN", "")
AG = os.environ.get("ATOMGIT_TOKEN", "")
UA = "pt-web-publisher/1.0"

NOTES_HEAD = (
    "bnb.mapleup.cn 网页版离线镜像\n\n"
    "- 资源包：按上游 manifest 偏移拼装的连续包，逐段与整包 SHA-256 校验通过\n"
    "- 程序包：上游 programCloud gzip 解压后 SHA-256 与 programSha 一致\n"
    "- 资产由 GitHub Actions 自动构建，构建事实见门户站 assets/status.json\n"
)


def log(msg: str) -> None:
    print(f"[publish] {msg}", flush=True)


def api(url: str, method: str = "GET", token: str = "", data: dict | None = None,
        headers: dict | None = None) -> tuple[int, bytes]:
    body = json.dumps(data).encode() if data is not None else None
    hd = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    if token:
        hd["Authorization"] = f"Bearer {token}"
    if body:
        hd["Content-Type"] = "application/json"
    if headers:
        hd.update(headers)
    req = urllib.request.Request(url, data=body, headers=hd, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def curl_upload(url: str, path: pathlib.Path, headers: dict) -> tuple[bool, str]:
    """curl 直传二进制，返回 (是否 2xx, 摘要)。"""
    cmd = ["curl", "-sS", "--max-time", "3300", "-X", "POST", "--data-binary", f"@{path}",
           "-o", "/dev/null", "-w", "%{http_code}"]
    for key, value in headers.items():
        cmd += ["-H", f"{key}: {value}"]
    cmd.append(url)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3400)
    code = (proc.stdout or "").strip()
    ok = proc.returncode == 0 and code.startswith("2")
    return ok, f"http={code} {proc.stderr[-200:] if proc.returncode else ''}"


def github_release() -> dict[str, str]:
    if not GH:
        log("无 GH_TOKEN，跳过 GitHub Release")
        return {}
    tag = TAG
    status, body = api(f"https://api.github.com/repos/{GH_REPO}/releases/tags/{tag}", token=GH)
    if status != 200:
        payload = {"tag_name": tag, "name": f"pt-web {tag}", "body": NOTES_HEAD, "draft": False, "prerelease": False}
        status, body = api(f"https://api.github.com/repos/{GH_REPO}/releases", "POST", GH, payload)
        if status not in (200, 201):
            log(f"GitHub Release 创建失败 {status} {body[:300]!r}")
            return {}
        log(f"GitHub Release 已创建 {tag}")
    else:
        log(f"GitHub Release 已存在 {tag}")
    rel = json.loads(body)
    upload_url = rel["upload_url"].split("{")[0]
    existing = {a["name"]: a for a in rel.get("assets", [])}

    files = sorted(p for p in REL.iterdir() if p.is_file())
    for path in files:
        if path.name in existing and existing[path.name].get("state") == "uploaded":
            log(f"  {path.name} 已存在，跳过")
            continue
        if path.name in existing:
            api(f"https://api.github.com/repos/{GH_REPO}/releases/assets/{existing[path.name]['id']}",
                "DELETE", GH)
        url = f"{upload_url}?name={urllib.parse.quote(path.name)}"
        ok, info = curl_upload(url, path, {
            "Authorization": f"Bearer {GH}",
            "Content-Type": "application/octet-stream",
            "Accept": "application/vnd.github+json",
        })
        log(f"  upload {path.name} {'ok' if ok else 'fail'} {info[:160] if not ok else ''}")

    status, body = api(f"https://api.github.com/repos/{GH_REPO}/releases/tags/{tag}", token=GH)
    out: dict[str, str] = {}
    if status == 200:
        rel = json.loads(body)
        for a in rel.get("assets", []):
            out[a["name"]] = a["browser_download_url"]
            if a.get("state") != "uploaded":
                log(f"  WARN {a['name']} state={a.get('state')}")
    return out


def atomgit_release() -> dict[str, str]:
    if not AG:
        log("无 ATOMGIT_TOKEN，跳过 AtomGit Release")
        return {}
    hdr = {"Authorization": f"Bearer {AG}"}
    branch = "master"
    st_b, body_b = api(f"https://atomgit.com/api/v5/repos/{AG_REPO}/branches/{branch}", token=AG, headers=hdr)
    if st_b != 200:
        branch = "main"
    payload = {
        "tag_name": TAG,
        "name": f"pt-web {TAG}",
        "body": NOTES_HEAD,
        "target_commitish": branch,
        "prerelease": False,
    }
    status, body = api(f"https://atomgit.com/api/v5/repos/{AG_REPO}/releases",
                       "POST", AG, payload, hdr)
    if status not in (200, 201):
        status2, body2 = api(f"https://atomgit.com/api/v5/repos/{AG_REPO}/releases/tags/{TAG}", token=AG, headers=hdr)
        if status2 != 200:
            log(f"AtomGit Release 创建失败 {status} {body[:300]!r}")
            return {}
        log(f"AtomGit Release 已存在 {TAG}")
    else:
        log(f"AtomGit Release 已创建 {TAG}")

    out: dict[str, str] = {}
    st0, body0 = api(f"https://atomgit.com/api/v5/repos/{AG_REPO}/releases/tags/{TAG}", token=AG, headers=hdr)
    existing: set[str] = set()
    if st0 == 200:
        existing = {a.get("name") or a.get("file_name") for a in json.loads(body0).get("assets", [])}
        if existing:
            log(f"  AtomGit 已有资产 {len(existing)} 个")
    for path in sorted(p for p in REL.iterdir() if p.is_file()):
        if path.name in existing:
            log(f"  {path.name} 已存在，跳过")
            continue
        q = urllib.parse.urlencode({"access_token": AG, "file_name": path.name})
        status, body = api(f"https://atomgit.com/api/v5/repos/{AG_REPO}/releases/{TAG}/upload_url?{q}",
                           token=AG, headers=hdr)
        if status != 200:
            status, body = api(
                f"https://atomgit.com/api/v5/repos/{AG_REPO}/releases/tags/{TAG}/upload_url?{q}",
                token=AG, headers=hdr)
        if status != 200:
            log(f"  {path.name} 获取 upload_url 失败 {status} {body[:200]!r}")
            continue
        info = json.loads(body)
        url = info.get("url") or info.get("upload_url")
        if not url:
            log(f"  {path.name} upload_url 响应无 url: {body[:200]!r}")
            continue
        hdrs = {"Content-Type": "application/octet-stream"}
        hdrs.update({k: v for k, v in (info.get("headers") or {}).items()})
        hargs: list[str] = []
        for k, v in hdrs.items():
            hargs += ["-H", f"{k}: {v}"]
        proc = subprocess.run(["curl", "-sS", "-X", "PUT", "-T", str(path), url, *hargs],
                              capture_output=True, text=True, timeout=3600)
        log(f"  upload {path.name} rc={proc.returncode} {(proc.stdout or proc.stderr)[:160]}")
        time.sleep(0.5)

    status, body = api(f"https://atomgit.com/api/v5/repos/{AG_REPO}/releases/tags/{TAG}", token=AG, headers=hdr)
    if status == 200:
        rel = json.loads(body)
        for a in rel.get("assets", []):
            name = a.get("name") or a.get("file_name")
            url = a.get("browser_download_url") or a.get("download_url")
            if name and url:
                out[name] = url
                log(f"  asset {name} {a.get('size')} B")
    return out


def main() -> int:
    if not TAG:
        log("TAG 未设置")
        return 1
    try:
        gh_urls = github_release()
    except Exception as exc:  # noqa: BLE001
        log(f"GitHub 发布异常: {exc}")
        gh_urls = {}
    try:
        ag_urls = atomgit_release()
    except Exception as exc:  # noqa: BLE001
        log(f"AtomGit 发布异常（不影响 GitHub 资产）: {exc}")
        ag_urls = {}
    result = {"tag": TAG, "github": gh_urls, "atomgit": ag_urls}
    pathlib.Path("out/release-urls.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"GitHub 资产 {len(gh_urls)} 个 / AtomGit 资产 {len(ag_urls)} 个")
    return 0 if (gh_urls or ag_urls) else 2


if __name__ == "__main__":
    sys.exit(main())
