#!/usr/bin/env python3
"""抓取 bnb 云资源包（526 分片）与游戏程序包，按上游偏移拼装并逐段校验。

输出 out/data：
  info.json / manifest.json / pack.bin / program.gz / app.<sha16>.mjs / build.json
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = os.environ.get("UPSTREAM", "https://bnb.mapleup.cn").rstrip("/")
API = BASE + "/api/cloud-assets/"
DATA = pathlib.Path("out/data")
UA = "pt-web-mirror/1.0 (+github actions)"
WORKERS = int(os.environ.get("WORKERS", "6"))
RANGE_CAP = 4 * 1024 * 1024


def log(msg: str) -> None:
    print(f"[pack] {msg}", flush=True)


def get_json(name: str, tries: int = 3) -> dict:
    last: Exception | None = None
    for i in range(tries):
        try:
            req = urllib.request.Request(API + name, headers={"User-Agent": UA, "Cache-Control": "no-store"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read())
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{name} 获取失败: {last}")


def get_bytes(url: str, tries: int = 3) -> bytes:
    last: Exception | None = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-store"})
            with urllib.request.urlopen(req, timeout=90) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url} 获取失败: {last}")


class Source:
    """临时签名地址有有效期（约 5 分钟），失败时刷新。"""

    def __init__(self) -> None:
        self.url: str | None = None
        self.at = 0.0

    def get(self, force: bool = False) -> str:
        if force or not self.url or time.time() - self.at > 180:
            payload = get_json("source")
            self.url = payload["url"]
            self.at = time.time()
            log(f"资源源刷新 -> {urllib.parse.urlparse(self.url).hostname}")
        return self.url


SRC = Source()


def fetch_range(url: str, start: int, size: int, tries: int = 4, resolver=None) -> bytes:
    """下载一个 Range 段；resolver 用于签名过期时换取新地址。"""
    end = start + size - 1
    last: Exception | None = None
    for attempt in range(tries):
        try:
            if attempt and resolver is not None:
                url = resolver()
            req = urllib.request.Request(
                url,
                headers={"Range": f"bytes={start}-{end}", "User-Agent": UA, "Accept": "*/*"},
            )
            with urllib.request.urlopen(req, timeout=180) as resp:
                if resp.status != 206:
                    raise RuntimeError(f"HTTP {resp.status}（上游要求 Range 206）")
                data = resp.read()
            if len(data) != size:
                raise RuntimeError(f"长度不符 {len(data)} != {size}")
            return data
        except Exception as exc:  # noqa: BLE001
            last = exc
            if resolver is not None:
                try:
                    url = resolver()
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"range {start}+{size} 下载失败: {last}")


def coalesce(chunks: list[dict]) -> list[dict]:
    ranges: list[dict] = []
    for chunk in chunks:
        last = ranges[-1] if ranges else None
        if not last or last["offset"] + last["size"] != chunk["offset"] or last["size"] + chunk["size"] > RANGE_CAP:
            last = {"offset": chunk["offset"], "size": 0, "chunks": []}
            ranges.append(last)
        last["size"] += chunk["size"]
        last["chunks"].append(chunk)
    return ranges


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download_pack(manifest: dict) -> tuple[pathlib.Path, bool]:
    chunks = manifest["chunks"]
    total = int(manifest["bytes"])
    pack_path = DATA / "pack.bin"

    if pack_path.exists() and pack_path.stat().st_size == total:
        log("已存在同尺寸 pack.bin，校验 SHA …")
        if sha256_file(pack_path) == manifest["sha256"]:
            log("pack.bin 复用，跳过下载")
            return pack_path, True
        log("pack.bin 校验不符，重新下载")

    log(f"manifest {len(chunks)} 分片 / {total} B")

    fd = os.open(pack_path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o644)
    os.ftruncate(fd, total)

    ranges = coalesce(chunks)
    log(f"合并为 {len(ranges)} 个 Range 请求，并发 {WORKERS}")

    state = {"bytes": 0, "chunks": 0, "done": 0}
    errors: list[BaseException] = []

    def handle(span: dict) -> None:
        data = fetch_range(SRC.get(), span["offset"], span["size"],
                           resolver=lambda: SRC.get(force=True))
        os.pwrite(fd, data, span["offset"])
        for chunk in span["chunks"]:
            off = chunk["offset"] - span["offset"]
            part = data[off: off + chunk["size"]]
            if len(part) != chunk["size"] or hashlib.sha256(part).hexdigest() != chunk["sha256"]:
                raise RuntimeError(f"分片校验失败 {chunk.get('name', chunk['sha256'][:8])}")
        state["bytes"] += span["size"]
        state["chunks"] += len(span["chunks"])
        state["done"] += 1
        if state["done"] % 10 == 0 or state["bytes"] >= total:
            log(f"{state['bytes']}/{total} B ({state['bytes'] * 100 // total}%) · "
                f"{state['chunks']}/{len(chunks)} 分片")

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [(span, pool.submit(handle, span)) for span in ranges]
        for span, fut in futures:
            try:
                fut.result()
            except BaseException as exc:  # noqa: BLE001
                log(f"段失败，单段重试 offset={span['offset']}: {exc}")
                try:
                    handle(span)
                except BaseException as exc2:  # noqa: BLE001
                    errors.append(exc2)
                    log(f"重试仍失败 offset={span['offset']}: {exc2}")
    os.close(fd)

    if errors:
        log(f"FATAL 仍有 {len(errors)} 个段失败: {errors[0]}")
        raise SystemExit(2)

    if pack_path.stat().st_size != total:
        log(f"FATAL pack 尺寸 {pack_path.stat().st_size} != {total}")
        raise SystemExit(2)

    log("整包 SHA-256 校验 …")
    got = sha256_file(pack_path)
    if got != manifest["sha256"]:
        log(f"FATAL 整包 SHA 不符 {got} != {manifest['sha256']}")
        raise SystemExit(2)
    log(f"整包 SHA 一致 {got}")
    return pack_path, False


def fetch_program_fallback(pc: dict) -> bytes:
    """上游程序源 403/超时时，从 jsDelivr packdata 分支取同一程序云包。"""
    repo = os.environ.get("GH_REPO", "").strip()
    want = pc["sha256"]
    size = int(pc["bytes"])
    hosts = ("cdn.jsdelivr.net", "testingcf.jsdelivr.net", "gcore.jsdelivr.net", "fastly.jsdelivr.net")
    if not repo:
        raise RuntimeError("GH_REPO 未设置，无法使用 jsDelivr 兜底")
    for host in hosts:
        url = f"https://{host}/gh/{repo}@packdata/program.mjs.gz"
        try:
            log(f"程序包兜底 -> {host}")
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=300) as resp:
                data = resp.read()
            if len(data) != size:
                raise RuntimeError(f"长度不符 {len(data)} != {size}")
            got = hashlib.sha256(data).hexdigest()
            if got != want:
                raise RuntimeError(f"SHA 不符 {got[:12]}")
            log(f"程序包兜底成功 {host} {len(data)} B")
            return data
        except Exception as exc:  # noqa: BLE001
            log(f"  兜底失败 {host}: {exc}")
    raise RuntimeError("程序包所有兜底来源均失败")


def download_program(info: dict) -> dict:
    pc = info.get("programCloud")
    meta = {
        "program": info.get("program"),
        "programBytes": info.get("programBytes"),
    }
    if not pc:
        log("上游无 programCloud，跳过程序包")
        return meta

    log(f"程序云包 {pc['bytes']} B / programSha {pc['programSha'][:12]}")
    psrc = get_json(f"program-source?sha256={pc['programSha']}")
    url = psrc["url"]
    log(f"程序源 -> {urllib.parse.urlparse(url).hostname}")

    try:
        packed = fetch_range(url, 0, int(pc["bytes"]), tries=5,
                             resolver=lambda: get_json(f"program-source?sha256={pc['programSha']}")["url"])
    except Exception as exc:  # noqa: BLE001
        log(f"程序源下载失败（{exc}），回退 jsDelivr packdata")
        packed = fetch_program_fallback(pc)
    got_gz = hashlib.sha256(packed).hexdigest()
    if got_gz != pc["sha256"]:
        log(f"FATAL 程序 gz SHA 不符 {got_gz} != {pc['sha256']}")
        raise SystemExit(2)

    raw = gzip.decompress(packed)
    got_raw = hashlib.sha256(raw).hexdigest()
    if got_raw != pc["programSha"]:
        log(f"FATAL 程序 SHA 不符 {got_raw} != {pc['programSha']}")
        raise SystemExit(2)

    (DATA / "program.gz").write_bytes(packed)
    app_name = pathlib.Path(info["program"]).name
    (DATA / app_name).write_bytes(raw)
    log(f"程序 ok: {app_name} {len(raw)} B")

    meta.update({
        "app_file": app_name,
        "program_sha": pc["programSha"],
        "program_gz_sha": pc["sha256"],
        "program_gz_bytes": int(pc["bytes"]),
        "program_integrity": pc["integrity"],
    })
    return meta


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    info = get_json("info")
    (DATA / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    if not info.get("enabled"):
        log("FATAL 上游云资源未启用")
        return 2

    manifest_raw = get_bytes(API + "manifest")
    manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
    if manifest_sha != info["manifestSha256"]:
        log(f"FATAL manifest SHA {manifest_sha} != {info['manifestSha256']}")
        return 2
    (DATA / "manifest.json").write_bytes(manifest_raw)
    manifest = json.loads(manifest_raw)
    log(f"manifest ok: sha {manifest_sha[:12]}")

    download_pack(manifest)
    prog = download_program(info)

    build = {
        "upstream": BASE,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "manifest_sha256": manifest_sha,
        "pack_bytes": int(manifest["bytes"]),
        "pack_sha256": manifest["sha256"],
        "chunks": len(manifest["chunks"]),
        "sections": manifest.get("sections", {}),
        "schedule": round(time.time() - t0, 1),
        **prog,
    }
    (DATA / "build.json").write_text(json.dumps(build, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"完成，用时 {build['schedule']}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

