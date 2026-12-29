#!/usr/bin/env python3
"""把改造后的离线壳 + 静态 API + 资源包分片打包成 GitHub Pages 可部署站点。

输出目录：out/dist/pages（直接作为 Pages 根）
  index.html cloud-*.mjs/css/js pack-shim.js
  assets/api/{info.json,manifest.bin,presentation.json,game.html,loading.bin,source.json,program.json}
  assets/pack/pack-{i}.bin program.mjs.gz

资源包按 SHARD 切片，前端通过 pack-shim.js 把跨片 Range 请求合成为一个
虚拟的 assets/pack/pack.bin，保持原壳的 sha256 校验链完全不变。
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(".")
SHELL = ROOT / "out/shell"
API = ROOT / "out/api"
DATA = ROOT / "out/data"
DIST = ROOT / "out/dist/pages"

SHARD = 64 * 1024 * 1024  # 每片 64 MiB，低于 Pages 单文件 100 MB 上限


def log(msg: str) -> None:
    print(f"[online] {msg}", flush=True)


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def copytree(src: pathlib.Path, dst: pathlib.Path) -> int:
    n = 0
    for item in sorted(src.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(src)
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, out)
        n += 1
    return n


def write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def split_pack(pack: pathlib.Path, outdir: pathlib.Path) -> tuple[list[dict], int]:
    outdir.mkdir(parents=True, exist_ok=True)
    parts: list[dict] = []
    total = pack.stat().st_size
    with pack.open("rb") as fh:
        idx = 0
        start = 0
        while start < total:
            size = min(SHARD, total - start)
            name = f"pack-{idx}.bin"
            target = outdir / name
            fh.seek(start)
            with target.open("wb") as out:
                left = size
                while left:
                    block = fh.read(min(1 << 20, left))
                    if not block:
                        raise SystemExit("[online] 资源包读取提前结束")
                    out.write(block)
                    left -= len(block)
            parts.append({"u": f"assets/pack/{name}", "s": start, "n": size})
            log(f"分片 {name} -> {size} B（offset {start}）")
            idx += 1
            start += size
    return parts, total


def shim_js(parts: list[dict], total: int) -> str:
    payload = json.dumps(parts, separators=(",", ":"))
    return f"""/* PATCH_ONLINE_V3 pack shim：把跨片 Range 请求合成单个虚拟资源包 */
(function(){{
  var PARTS={payload};
  var TOTAL={total};
  var TARGET='/assets/pack/pack.bin';
  var native=globalThis.fetch.bind(globalThis);
  function partAt(off){{for(var i=0;i<PARTS.length;i++){{var p=PARTS[i];if(off>=p.s&&off<p.s+p.n)return p;}}return null;}}
  async function readRange(a,b,init){{
    var out=new Uint8Array(b-a+1),off=a,sig=init&&init.signal;
    while(off<=b){{
      var p=partAt(off);
      if(!p)throw new Error('资源分片越界');
      var rel=off-p.s,len=Math.min(b-off+1,p.n-rel);
      var url=new URL(p.u,document.baseURI).href;
      var r=await native(url,{{headers:{{Range:'bytes='+rel+'-'+(rel+len-1)}},cache:'no-store',credentials:'omit',signal:sig}});
      if(r.status!==206&&r.status!==200)throw new Error('资源分片读取失败 '+r.status);
      var buf=new Uint8Array(await r.arrayBuffer());
      if(r.status===200)buf=buf.slice(rel,rel+len);
      if(buf.byteLength!==len)throw new Error('资源分片长度异常');
      out.set(buf,off-a);off+=len;
    }}
    return out;
  }}
  globalThis.__bnb2Fetch=async function(input,init){{
    var raw=typeof input==='string'?input:(input&&input.url)||'';
    var abs=new URL(raw,document.baseURI);
    if(!abs.pathname.endsWith(TARGET))return native(input,init);
    var h=(init&&init.headers)||{{}};
    var range=h.Range||h.range||(input&&input.headers&&input.headers.get&&input.headers.get('Range'));
    var m=/^bytes=(\\d+)-(\\d+)$/.exec(range||'');
    if(!m)throw new Error('资源包必须按 Range 读取');
    var a=+m[1],b=Math.min(+m[2],TOTAL-1);
    if(a>b)throw new Error('资源包范围无效');
    var body=await readRange(a,b,init);
    return new Response(body,{{status:206,headers:{{'Content-Range':'bytes '+a+'-'+b+'/'+TOTAL,'Content-Length':String(body.byteLength),'Accept-Ranges':'bytes','Content-Type':'application/octet-stream'}}}});
  }};
}})();
"""


def main() -> int:
    for need in (SHELL / "cloud-cache.mjs", API / "info.json", API / "manifest.json"):
        if not need.exists():
            raise SystemExit(f"[online] 缺少输入：{need}")
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)

    n = copytree(SHELL, DIST)
    log(f"前端壳 {n} 个文件")

    api_out = DIST / "assets/api"
    api_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(API / "info.json", api_out / "info.json")
    shutil.copy2(API / "manifest.json", api_out / "manifest.bin")
    shutil.copy2(API / "presentation.json", api_out / "presentation.json")
    shutil.copy2(API / "game.html", api_out / "game.html")
    if (API / "loading.bin").exists():
        shutil.copy2(API / "loading.bin", api_out / "loading.bin")
    info = json.loads((API / "info.json").read_text("utf-8"))
    log(f"manifest sha256={info.get('manifestSha256')} program={info.get('program')}")

    pack = DATA / "pack.bin"
    program_gz = DATA / "program.gz"
    if not pack.exists():
        raise SystemExit("[online] 缺少 out/data/pack.bin（先跑 tools/fetch_pack.py）")
    parts, total = split_pack(pack, DIST / "assets/pack")
    write(DIST / "pack-shim.js", shim_js(parts, total))

    if program_gz.exists():
        shutil.copy2(program_gz, DIST / "assets/pack/program.mjs.gz")
        write(api_out / "program.json", json.dumps({"url": "assets/pack/program.mjs.gz"}, ensure_ascii=False))
    else:
        raise SystemExit("[online] 缺少 out/data/program.gz")

    write(api_out / "source.json", json.dumps({"url": "assets/pack/pack.bin"}, ensure_ascii=False))
    write(DIST / ".nojekyll", "")

    manifest_sha = sha256_file(api_out / "manifest.bin")
    if manifest_sha != info.get("manifestSha256"):
        raise SystemExit(f"[online] manifest sha256 不符：{manifest_sha}")
    pack_sha = sha256_file(pack)

    files = []
    for item in sorted(DIST.rglob("*")):
        if item.is_file():
            files.append(
                {
                    "path": str(item.relative_to(DIST)),
                    "bytes": item.stat().st_size,
                    "sha256": sha256_file(item),
                }
            )
    write(
        api_out / "online.json",
        json.dumps(
            {
                "schema": "bnb2-pages-online-1",
                "manifestSha256": info.get("manifestSha256"),
                "packSha256": pack_sha,
                "packBytes": total,
                "shard": SHARD,
                "parts": parts,
                "files": files,
            },
            ensure_ascii=False,
            indent=1,
        ),
    )

    size = sum(f["bytes"] for f in files)
    log(f"Pages 产物就绪：{len(files)} 个文件 / {size/1048576:.2f} MiB / 资源分片 {len(parts)} 片")
    return 0


if __name__ == "__main__":
    sys.exit(main())
