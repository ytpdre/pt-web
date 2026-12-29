#!/usr/bin/env python3
"""把改造后的离线壳 + 静态 API + 资源包分片打包成 GitHub Pages 可部署站点。

输出目录：out/dist/pages（直接作为 Pages 根）
  index.html cloud-*.mjs/css/js pack-shim.js
  assets/api/{info.json,manifest.bin,presentation.json,game.html,loading.bin,source.json,program.json}
  assets/pack/pack-{i}.bin（64 MiB 同源分片，Pages 兜底）

另输出 out/dist/jsd（推送到 packdata 分支，供 jsDelivr 多节点加速）
  pack-{NN}.bin（8 MiB）、program.mjs.gz、loading.bin、jsd.json

前端 pack-shim.js 把跨片 Range 请求合成虚拟 assets/pack/pack.bin：
优先 jsDelivr 整片读取（国内 CDN、带 CORS），失败降级到 gh-proxy 与同源分片。
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import sys

ROOT = pathlib.Path(".")
SHELL = ROOT / "out/shell"
API = ROOT / "out/api"
DATA = ROOT / "out/data"
DIST = ROOT / "out/dist/pages"
JSD = ROOT / "out/dist/jsd"

SHARD = 64 * 1024 * 1024        # Pages 同源兜底分片
JSD_SHARD = 8 * 1024 * 1024     # jsDelivr 单文件上限 20 MB，取 8 MiB
JSD_BRANCH = "packdata"
JSD_HOSTS = ["cdn.jsdelivr.net", "testingcf.jsdelivr.net", "gcore.jsdelivr.net", "fastly.jsdelivr.net"]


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


def split_pack(pack: pathlib.Path, outdir: pathlib.Path, shard: int, url_prefix: str = "") -> tuple[list[dict], int]:
    outdir.mkdir(parents=True, exist_ok=True)
    parts: list[dict] = []
    total = pack.stat().st_size
    with pack.open("rb") as fh:
        idx = 0
        start = 0
        while start < total:
            size = min(shard, total - start)
            name = f"pack-{idx}.bin" if shard >= 16 * 1024 * 1024 else f"pack-{idx:02d}.bin"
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
            parts.append({"u": url_prefix + name, "s": start, "n": size})
            idx += 1
            start += size
    return parts, total


def release_ref() -> tuple[str, str]:
    tag = os.environ.get("TAG", "").strip()
    if not tag:
        info = json.loads((API / "info.json").read_text("utf-8"))
        tag = "v-" + info["manifestSha256"][:8]
    repo = os.environ.get("GH_REPO", "ytpdre/pt-web").strip() or "ytpdre/pt-web"
    return tag, repo


SHIM_TEMPLATE = r"""/* PATCH_ONLINE_V5 pack shim：jsDelivr 分片主源 + 代理与同源分片兜底 */
(function(){
  var PARTS=__PARTS__;
  var TOTAL=__TOTAL__;
  var REL=__REL__;
  var JSD=__JSD__;
  var JB=__JSD_BASE__;
  var TARGET='/assets/pack/pack.bin';
  var PROG='/assets/pack/program.mjs.gz', PROGB=__PROGB__;
  var SZ=JSD.shard||8388608;
  var BLK=262144, BTMO=30000, JTMO=120000, SEM=3, CACHEMAX=3;
  var native=globalThis.fetch.bind(globalThis);
  var penalty={}, cache={}, corder=[], inflight={}, sem=0;
  var SRCS=[];
  (function(){for(var i=0;i<JB.length;i++)SRCS.push({id:'jsd'+i,kind:'jsd',base:JB[i]});})();
  SRCS.push({id:'proxy',kind:'single',base:'https://gh-proxy.com/'+REL});
  SRCS.push({id:'pages',kind:'parts'});
  function rank(){return SRCS.slice().sort(function(a,b){var pa=penalty[a.id]||0,pb=penalty[b.id]||0;return pa-pb;});}
  function bad(id){penalty[id]=(penalty[id]||0)+2;}
  function good(id){penalty[id]=Math.max(0,(penalty[id]||0)-1);}
  function partAt(off){for(var i=0;i<PARTS.length;i++){var p=PARTS[i];if(off>=p.s&&off<p.s+p.n)return p;}return null;}
  function remember(k,v){cache[k]=v;corder.push(k);while(corder.length>CACHEMAX){var k0=corder.shift();if(k0!==k)delete cache[k0];}}
  async function shard(src,idx){
    var key=src.id+'#'+idx;
    if(cache[key])return cache[key];
    if(inflight[key])return inflight[key];
    var p=(async function(){
      while(sem>=SEM)await new Promise(function(r){setTimeout(r,100);});
      sem++;
      var ac=new AbortController(),tm=setTimeout(function(){ac.abort();},JTMO);
      try{
        var r=await native(src.base+JSD.files[idx],{cache:'force-cache',credentials:'omit',signal:ac.signal});
        if(!r.ok)throw new Error('jsd HTTP '+r.status);
        var buf=new Uint8Array(await r.arrayBuffer());
        var want=Math.min(SZ,TOTAL-idx*SZ);
        if(buf.byteLength!==want)throw new Error('jsd 长度 '+buf.byteLength+'/'+want);
        remember(key,buf);
        return buf;
      } finally {clearTimeout(tm);sem--;delete inflight[key];}
    })();
    inflight[key]=p;return p;
  }
  async function rblock(src,off,len,out,base){
    var q;
    if(src.kind==='single')q={url:src.base,a:off,b:off+len-1};
    else{
      var p=partAt(off);
      if(!p)throw new Error('资源分片越界');
      var s=off-p.s;
      if(s+len>p.n)throw new Error('资源分片跨界');
      q={url:new URL(p.u,document.baseURI).href,a:s,b:s+len-1};
    }
    var ac=new AbortController(),tm=setTimeout(function(){ac.abort();},BTMO);
    try{
      var r=await native(q.url,{headers:{Range:'bytes='+q.a+'-'+q.b},cache:'no-store',credentials:'omit',signal:ac.signal});
      if(r.status!==206&&r.status!==200)throw new Error('HTTP '+r.status);
      var buf=new Uint8Array(await r.arrayBuffer());
      if(r.status===200)buf=buf.subarray(q.a,q.b+1);
      if(buf.byteLength!==len)throw new Error('长度异常 '+buf.byteLength+'/'+len);
      out.set(buf,off-base);
    } finally {clearTimeout(tm);}
  }
  async function rangeFill(src,from,to,out,base){
    var offs=[],i;
    for(i=from;i<to;i+=BLK)offs.push(i);
    var cur=0;
    async function worker(){
      while(cur<offs.length){var off=offs[cur++];var len=Math.min(BLK,to-off);await rblock(src,off,len,out,base);}
    }
    var ws=[];for(i=0;i<4;i++)ws.push(worker());
    await Promise.all(ws);
  }
  async function fill(out,base,from,to){
    var segs=[],cur=from;
    while(cur<to){var e=Math.min(to,(Math.floor(cur/SZ)+1)*SZ);segs.push([cur,e]);cur=e;}
    for(var s=0;s<segs.length;s++){
      var a=segs[s][0],b=segs[s][1],done=false,last=null,ro=rank();
      for(var k=0;k<ro.length&&!done;k++){
        var src=ro[k];
        try{
          if(src.kind==='jsd'){
            var idx=Math.floor(a/SZ),buf=await shard(src,idx);
            out.set(buf.subarray(a-idx*SZ,b-idx*SZ),a-base);
          }else{
            await rangeFill(src,a,b,out,base);
          }
          good(src.id);done=true;
        }catch(e){bad(src.id);last=e;}
      }
      if(!done)throw last||new Error('资源读取失败');
    }
  }
  async function programPack(input,init){
    var h=(init&&init.headers)||{};
    var range=h.Range||h.range||(input&&input.headers&&input.headers.get&&input.headers.get('Range'));
    var m=/^bytes=(\d+)-(\d*)$/.exec(range||'');
    var a=m?+m[1]:0, b=m&&m[2]?Math.min(+m[2],PROGB-1):PROGB-1;
    if(a>b)throw new Error('程序包范围无效');
    var len=b-a+1, order=rank().filter(function(s){return s.kind==='jsd';}), last=null;
    for(var i=0;i<order.length;i++){
      var src=order[i], ac=new AbortController(), tm=setTimeout(function(){ac.abort();},60000);
      try{
        var r=await native(src.base+'program.mjs.gz',{headers:{Range:'bytes='+a+'-'+b},cache:'force-cache',credentials:'omit',signal:ac.signal});
        if(r.status!==200&&r.status!==206)throw new Error('jsd 程序 HTTP '+r.status);
        var buf=new Uint8Array(await r.arrayBuffer());
        if(r.status===200)buf=buf.subarray(a,b+1);
        if(buf.byteLength!==len)throw new Error('jsd 程序长度 '+buf.byteLength+'/'+len);
        good(src.id);
        return new Response(buf,{status:206,headers:{'Content-Range':'bytes '+a+'-'+b+'/'+PROGB,'Content-Length':String(len),'Accept-Ranges':'bytes','Content-Type':'application/octet-stream'}});
      }catch(e){last=e;}finally{clearTimeout(tm);}
    }
    return native(input,init);
  }
  globalThis.__bnb2Fetch=async function(input,init){
    var raw=typeof input==='string'?input:(input&&input.url)||'';
    var abs=new URL(raw,document.baseURI);
    if(abs.pathname.endsWith(PROG))return programPack(input,init);
    if(!abs.pathname.endsWith(TARGET))return native(input,init);
    var h=(init&&init.headers)||{};
    var range=h.Range||h.range||(input&&input.headers&&input.headers.get&&input.headers.get('Range'));
    var m=/^bytes=(\d+)-(\d*)$/.exec(range||'');
    if(!m)throw new Error('资源包必须按 Range 读取');
    var a=+m[1],b=m[2]?Math.min(+m[2],TOTAL-1):TOTAL-1;
    if(a>b)throw new Error('资源包范围无效');
    var out=new Uint8Array(b-a+1);
    await fill(out,a,a,b+1);
    return new Response(out,{status:206,headers:{'Content-Range':'bytes '+a+'-'+b+'/'+TOTAL,'Content-Length':String(out.byteLength),'Accept-Ranges':'bytes','Content-Type':'application/octet-stream'}});
  };
})();
"""


def shim_js(parts: list[dict], total: int, tag: str, repo: str, jsd: dict, prog_bytes: int = 0) -> str:
    payload = json.dumps(parts, separators=(",", ":"))
    short = tag[2:] if tag.startswith("v-") else tag
    rel = f"https://github.com/{repo}/releases/download/{tag}/pt-web-resources-{short}.bnbpack"
    bases = json.dumps([f"https://{h}/gh/{repo}@{JSD_BRANCH}/" for h in JSD_HOSTS])
    jsd_meta = json.dumps({"shard": jsd["shard"], "files": jsd["files"]}, separators=(",", ":"))
    return (
        SHIM_TEMPLATE.replace("__PARTS__", payload)
        .replace("__TOTAL__", str(total))
        .replace("__PROGB__", str(prog_bytes))
        .replace("__REL__", json.dumps(rel))
        .replace("__JSD__", jsd_meta)
        .replace("__JSD_BASE__", bases)
    )


GAME_SHIM_MARK = "pt-web-health-shim"
GAME_SHIM = (
    "<!--pt-web-health-shim--><script>(function(){"
    "var B=new URL('../../',location.href).href.replace(/\\/$/,'');"
    "var f=globalThis.fetch&&globalThis.fetch.bind(globalThis);"
    "if(!f)return;"
    "globalThis.__bnb2Fetch=function(u,o){"
    "var s=typeof u==='string'?u:(u&&u.url)||'';"
    "if(s.indexOf('/api/web/v1/health')===0){"
    "return Promise.resolve(new Response(JSON.stringify({ok:true,time:Date.now()}),"
    "{status:200,headers:{'content-type':'application/json','cache-control':'no-store'}}));}"
    "return f(u,o);};})();</script>"
)


def write_game_html(src: pathlib.Path, dst: pathlib.Path) -> None:
    """复制 game.html 并注入同源 health 探测 shim，避免子路径部署下 /api/web/v1/health 404。"""
    text = src.read_text("utf-8")
    if GAME_SHIM_MARK not in text:
        if "</head>" in text:
            text = text.replace("</head>", GAME_SHIM + "</head>", 1)
        else:
            text = GAME_SHIM + text
        log("game.html 注入 health shim")
    write(dst, text)


def main() -> int:
    for need in (SHELL / "cloud-cache.mjs", API / "info.json", API / "manifest.json"):
        if not need.exists():
            raise SystemExit(f"[online] 缺少输入：{need}")
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    if JSD.exists():
        shutil.rmtree(JSD)
    JSD.mkdir(parents=True)

    n = copytree(SHELL, DIST)
    log(f"前端壳 {n} 个文件")

    api_out = DIST / "assets/api"
    api_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(API / "info.json", api_out / "info.json")
    shutil.copy2(API / "manifest.json", api_out / "manifest.bin")
    shutil.copy2(API / "presentation.json", api_out / "presentation.json")
    write_game_html(API / "game.html", api_out / "game.html")
    if (API / "loading.bin").exists():
        shutil.copy2(API / "loading.bin", api_out / "loading.bin")
    info = json.loads((API / "info.json").read_text("utf-8"))
    log(f"manifest sha256={info.get('manifestSha256')} program={info.get('program')}")

    pack = DATA / "pack.bin"
    program_gz = DATA / "program.gz"
    if not pack.exists():
        raise SystemExit("[online] 缺少 out/data/pack.bin（先跑 tools/fetch_pack.py）")
    if not program_gz.exists():
        raise SystemExit("[online] 缺少 out/data/program.gz")

    # Pages 同源兜底分片
    parts, total = split_pack(pack, DIST / "assets/pack", SHARD, "assets/pack/")
    shutil.copy2(program_gz, DIST / "assets/pack/program.mjs.gz")
    write(api_out / "source.json", json.dumps({"url": "assets/pack/pack.bin"}, ensure_ascii=False))

    # jsDelivr 分片（packdata 分支）
    jsd_parts, jsd_total = split_pack(pack, JSD, JSD_SHARD)
    if jsd_total != total:
        raise SystemExit("[online] jsd 分片总长与包长不符")
    shutil.copy2(program_gz, JSD / "program.mjs.gz")
    if (API / "loading.bin").exists():
        shutil.copy2(API / "loading.bin", JSD / "loading.bin")
    tag, repo = release_ref()
    jsd_meta = {
        "schema": "bnb2-jsd-1",
        "shard": JSD_SHARD,
        "total": total,
        "files": [p["u"] for p in jsd_parts],
        "sizes": [p["n"] for p in jsd_parts],
        "packSha256": sha256_file(pack),
        "manifestSha256": info.get("manifestSha256"),
        "tag": tag,
        "repo": repo,
        "branch": JSD_BRANCH,
    }
    write(JSD / "jsd.json", json.dumps(jsd_meta, ensure_ascii=False, indent=1))
    log(f"jsd 分片 {len(jsd_parts)} 片 / {total/1048576:.2f} MiB")

    # 程序包走 jsDelivr（壳已放宽 Range 要求）
    write(api_out / "program.json", json.dumps({"url": "assets/pack/program.mjs.gz"}, ensure_ascii=False))
    log("程序包源 = assets/pack/program.mjs.gz（Pages 同源）")

    write(DIST / "pack-shim.js", shim_js(parts, total, tag, repo, jsd_meta, program_gz.stat().st_size))

    write(DIST / ".nojekyll", "")

    manifest_sha = sha256_file(api_out / "manifest.bin")
    if manifest_sha != info.get("manifestSha256"):
        raise SystemExit(f"[online] manifest sha256 不符：{manifest_sha}")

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
                "schema": "bnb2-pages-online-2",
                "manifestSha256": info.get("manifestSha256"),
                "packSha256": jsd_meta["packSha256"],
                "packBytes": total,
                "shard": SHARD,
                "parts": parts,
                "jsd": {"shard": JSD_SHARD, "files": jsd_meta["files"], "hosts": JSD_HOSTS, "branch": JSD_BRANCH},
                "files": files,
            },
            ensure_ascii=False,
            indent=1,
        ),
    )

    size = sum(f["bytes"] for f in files)
    log(f"Pages 产物就绪：{len(files)} 个文件 / {size/1048576:.2f} MiB / 兜底分片 {len(parts)} 片")
    return 0


if __name__ == "__main__":
    sys.exit(main())

