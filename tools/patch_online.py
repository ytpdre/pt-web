#!/usr/bin/env python3
"""把上游离线壳改造为可部署在 GitHub Pages 子路径（/pt-web/）的在线版。

改造目标：前端完全同源运行，资源包与程序包由 Pages 自己托管的分片提供，
不再依赖上游 OSS、Release 或第三方跨域代理。

输入：out/shell（fetch_shell.py 抓下的原样壳）、out/api
输出：out/shell 就地改造（幂等标记 PATCH_ONLINE_V5）
"""
from __future__ import annotations

import pathlib
import shutil
import sys

SHELL = pathlib.Path("out/shell")
MARK = "PATCH_ONLINE_V5"


def log(msg: str) -> None:
    print(f"[patch] {msg}", flush=True)


def must(text: str, old: str, new: str, tag: str, count: int | None = None) -> str:
    got = text.count(old)
    if got == 0:
        raise SystemExit(f"[patch] 未命中 {tag}：{old[:90]}")
    if count is not None and got != count:
        raise SystemExit(f"[patch] 命中次数异常 {tag}：got={got} want={count}")
    return text.replace(old, new)


def patch_cache(src: str) -> str:
    src = must(
        src,
        "const net=globalThis.fetch.bind(globalThis), base='/api/cloud-assets/', CH='bnb2-web2-cloud-v1';",
        "const BNB_ROOT=new URL('./',import.meta.url).href.replace(/\\/$/,'');"
        "const net=(i,o)=>globalThis.__bnb2Fetch?globalThis.__bnb2Fetch(i,o):globalThis.fetch(i,o),"
        " base=BNB_ROOT+'/assets/api/', CH='bnb2-web2-cloud-v1';",
        "cache:base",
        1,
    )
    src = must(src, "net(base+'manifest'", "net(base+'manifest.bin'", "cache:manifest-name", 1)
    src = must(src, "fetchJson('info')", "fetchJson('info.json')", "cache:info-name", 1)
    src = must(src, "fetchJson('source'", "fetchJson('source.json'", "cache:source-name", 1)
    src = must(src, "path==='source'", "path.startsWith('source')", "cache:source-errmsg", 1)
    src = must(
        src,
        "const u=new URL(v.url);",
        "const u=new URL(v.url,location.href);",
        "cache:source-url",
        1,
    )
    src = must(
        src,
        "if(u.protocol!=='https:'||u.username||u.password||u.port||u.hash||"
        "(u.hostname!=='qd-tjwq-person.tjtele.com'&&!/(^|\\.)(189\\.cn|mini189\\.cn|ctyun\\.cn)$/.test(u.hostname)))"
        "throw Error('游戏资源下载地址无效');",
        "if(u.username||u.password||!['https:','http:'].includes(u.protocol))throw Error('游戏资源下载地址无效');",
        "cache:source-host",
        1,
    )
    src = must(
        src,
        "net(base+'program-source?sha256='+c.programSha,",
        "net(base+'program.json',",
        "cache:program-endpoint",
        1,
    )
    src = must(
        src,
        "const {url}=await link.json(),node=new URL(url);",
        "const {url}=await link.json(),node=new URL(url,location.href);",
        "cache:program-url",
        1,
    )
    src = must(
        src,
        "if(node.protocol!=='https:'||node.username||node.password||node.port||node.hash||"
        "(node.hostname!=='qd-tjwq-person.tjtele.com'&&!/(^|\\.)(189\\.cn|mini189\\.cn|ctyun\\.cn)$/.test(node.hostname)))"
        "throw Error('游戏程序下载地址无效');",
        "if(node.username||node.password||!['https:','http:'].includes(node.protocol))"
        "throw Error('游戏程序下载地址无效');",
        "cache:program-host",
        1,
    )
    src = src.replace("redirect:'error'", "redirect:'follow'")
    src = must(
        src,
        "new URL('/cloud-sw.mjs?v=bnb2-ws-v2-e09b30b42ca363cf-r125',location.origin).href",
        "new URL(BNB_ROOT+'/cloud-sw.mjs?v=bnb2-ws-v2-e09b30b42ca363cf-r126',location.origin).href",
        "cache:sw-url",
        1,
    )
    src = must(
        src,
        "location.replace('/play?ready='+encodeURIComponent(grant));",
        "location.replace(BNB_ROOT+'/play?ready='+encodeURIComponent(grant));",
        "cache:play-url",
        1,
    )
    src = must(
        src,
        "signal:AbortSignal.any([signal,AbortSignal.timeout(90000)])",
        "signal:AbortSignal.any([signal,AbortSignal.timeout(180000)])",
        "cache:pack-timeout",
        1,
    )
    src = must(
        src,
        "if(r.status===206)return r;",
        "if(r.status===206||r.status===200)return r;",
        "cache:program-200",
        1,
    )
    src = must(
        src,
        "if(r.status!==206||range&&range!==",
        "if((r.status!==206&&r.status!==200)||range&&range!==",
        "cache:program-range-guard",
        1,
    )
    src = must(
        src,
        "const ctl=AbortSignal.any([signal,AbortSignal.timeout(75000)]);",
        "const ctl=AbortSignal.any([signal,AbortSignal.timeout(180000)]);",
        "cache:program-timeout",
        1,
    )
    return src


def patch_sw(src: str) -> str:
    src = must(
        src,
        "const base=location.origin;\nconst jump=()=>Response.redirect(base+'/',302);",
        "const base=location.origin;\n"
        "const SWB=new URL('./',new URL(import.meta.url)).pathname.replace(/\\/$/,'');\n"
        "const rel=p=>p.startsWith(SWB)?(p.slice(SWB.length)||'/'):p;\n"
        "const jump=()=>Response.redirect(base+SWB+'/',302);",
        "sw:base",
        1,
    )
    src = must(
        src,
        "new URL(e.source.url).pathname!=='/'",
        "rel(new URL(e.source.url).pathname)!=='/'",
        "sw:message-scope",
        1,
    )
    src = must(
        src,
        "const page=await net('/api/cloud-assets/game',{headers:{'X-Bnb2-Asset-Pin':ticket.pin},redirect:'error',cache:'no-store',signal:AbortSignal.timeout(12000)});\n"
        " if(!page.ok||page.headers.get('X-Bnb2-Asset-Pin')!==ticket.pin)return jump();",
        "const page=await net(SWB+'/assets/api/game.html',{redirect:'follow',cache:'no-store',signal:AbortSignal.timeout(12000)});\n"
        " if(!page.ok)return jump();",
        "sw:game",
        1,
    )
    src = must(
        src,
        "let html=await page.text(),policy=csp;",
        "let html=await page.text(),policy=csp;\n"
        " html=html.replace(/(src|href)=\"\\/(?!\\/)/g,'$1=\"'+SWB+'/');",
        "sw:html-prefix",
        1,
    )
    src = must(
        src,
        "const csp=\"default-src 'self'; script-src 'self';",
        "const csp=\"default-src 'self'; script-src 'self' 'unsafe-inline' https://hm.baidu.com/hm.js;",
        "sw:csp-inline",
        1,
    )
    src = must(
        src,
        "if(metricsHash?.length===44&&/^[A-Za-z0-9+/]{43}=$/.test(metricsHash)){",
        "if(false){",
        "sw:csp-metrics",
        1,
    )
    src = must(
        src,
        "net('/api/cloud-assets/presentation'",
        "net(SWB+'/assets/api/presentation.json'",
        "sw:presentation",
        1,
    )
    src = must(
        src,
        "<link rel=\"stylesheet\" href=\"/cloud-loading.css?v=loading-progress-r9\">"
        "<script type=\"module\" src=\"/cloud-loading-view.mjs?v=loading-progress-r9\"></script>",
        "<link rel=\"stylesheet\" href=\"'+SWB+'/cloud-loading.css?v=loading-progress-r9\">"
        "<script type=\"module\" src=\"'+SWB+'/cloud-loading-view.mjs?v=loading-progress-r9\"></script>",
        "sw:inject-loading",
        1,
    )
    src = must(
        src,
        "tag+'<script src=\"/cloud-loading-menu.js?v=loading-progress-r9\"></script>'",
        "tag+'<script src=\"'+SWB+'/cloud-loading-menu.js?v=loading-progress-r9\"></script>'",
        "sw:inject-menu",
        1,
    )
    old_head = (
        "self.addEventListener('fetch',e=>{\n"
        " const u=new URL(e.request.url),m=e.request.method;\n"
        " if(u.origin!==base||!['GET','HEAD'].includes(m))return;\n"
        " if(u.pathname==='/play')"
    )
    new_head = (
        "self.addEventListener('fetch',e=>{\n"
        " const u=new URL(e.request.url),m=e.request.method;\n"
        " if(u.origin!==base||!['GET','HEAD'].includes(m))return;\n"
        " const vp=rel(u.pathname),vurl=new URL(u);vurl.pathname=vp;\n"
        " if(vp==='/play')"
    )
    src = must(src, old_head, new_head, "sw:fetch-head", 1)
    src = must(
        src,
        "!u.search&&/^\\/web2-app\\/app\\.[a-f0-9]{16}\\.mjs$/.test(u.pathname)",
        "!u.search&&/^\\/web2-app\\/app\\.[a-f0-9]{16}\\.mjs$/.test(vp)",
        "sw:program-path",
        1,
    )
    src = must(
        src,
        "cache=>cache.match(u.pathname)",
        "cache=>cache.match(vp)",
        "sw:program-cache",
        1,
    )
    src = must(
        src,
        "===u.pathname.slice('/web2-app/app.'.length,-4)",
        "===vp.slice('/web2-app/app.'.length,-4)",
        "sw:program-sha",
        1,
    )
    src = must(
        src,
        "if(privatePath(u.pathname)||!assetPath(u.pathname))return;",
        "if(privatePath(vp)||!assetPath(vp))return;",
        "sw:private-path",
        1,
    )
    src = must(
        src,
        "const read=await state.load,r=await read(u,e.request);",
        "const read=await state.load,r=await read(vurl,e.request);",
        "sw:read-url",
        1,
    )
    src = must(
        src,
        "connect-src 'self' https://qd-tjwq-person.tjtele.com",
        "connect-src 'self' https://cdn.jsdelivr.net https://testingcf.jsdelivr.net https://gcore.jsdelivr.net https://fastly.jsdelivr.net https://gh-proxy.com https://ghproxy.net https://qd-tjwq-person.tjtele.com https://hm.baidu.com",
        "sw:csp-connect",
        1,
    )
    src = must(
        src,
        "img-src 'self' blob:;",
        "img-src 'self' blob: https://cdn.jsdelivr.net https://testingcf.jsdelivr.net https://gcore.jsdelivr.net https://fastly.jsdelivr.net https://hm.baidu.com;",
        "sw:csp-img",
        1,
    )
    return src


def patch_loading_view(src: str) -> str:
    src = "const LBASE=new URL('./',import.meta.url).href.replace(/\\/$/,'');\n" + src
    src = must(
        src,
        "const r=await fetch('/api/cloud-assets/loading-source?sha256='+loadingPin,",
        "const r=await fetch(new URL('./assets/api/loading.bin',import.meta.url).href,",
        "view:source",
        1,
    )
    src = must(
        src,
        "const u=new URL((await r.json()).url);",
        "const u=new URL(r.url);",
        "view:url",
        1,
    )
    src = src.replace("redirect:'error'", "redirect:'follow'")
    src = src.replace("loadingIndex[i][0]", "LBASE+loadingIndex[i][0]")
    return src


def patch_menu(src: str) -> str:
    return must(
        src,
        "await import('/cloud-cache.mjs?v=program-ui-v2');",
        "await import('./cloud-cache.mjs?v=program-ui-v2');",
        "menu:import",
        1,
    )


def patch_index(src: str) -> str:
    src = must(
        src,
        'href="/cloud-loading.css?v=loading-progress-r9"',
        'href="cloud-loading.css?v=loading-progress-r9"',
        "index:css",
        1,
    )
    src = must(
        src,
        'src="/cloud-loading-menu.js?v=loading-progress-r9"',
        'src="cloud-loading-menu.js?v=loading-progress-r9"',
        "index:menu",
        1,
    )
    src = must(src, "</head>", '<script src="pack-shim.js"></script></head>', "index:shim", 1)
    return src


def restore_base() -> None:
    orig = pathlib.Path("out/shell.orig")
    if orig.exists():
        shutil.rmtree(SHELL)
        shutil.copytree(orig, SHELL)
        log("已从 out/shell.orig 恢复原始壳")
    else:
        shutil.copytree(SHELL, orig)
        log("已备份原始壳到 out/shell.orig")


def main() -> int:
    restore_base()
    targets = {
        "cloud-cache.mjs": patch_cache,
        "cloud-sw.mjs": patch_sw,
        "cloud-loading-view.mjs": patch_loading_view,
        "cloud-loading-menu.js": patch_menu,
        "index.html": patch_index,
    }
    for name, fn in targets.items():
        path = SHELL / name
        src = path.read_text("utf-8")
        if MARK in src:
            log(f"{name} 已改造，跳过")
            continue
        src = fn(src)
        if name.endswith(".mjs") or name.endswith(".js"):
            src = f"/* {MARK} */\n" + src
        path.write_text(src, "utf-8")
        log(f"{name} 改造完成（{len(src)} B）")
    log("全部改造完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
