#!/usr/bin/env python3
"""把上游站点壳改造为可离线运行的镜像前端，patch 规则全部显式声明。"""
from __future__ import annotations

import pathlib
import re
import sys


def log(msg: str) -> None:
    print(f"[patch] {msg}", flush=True)


ALLOW_PRELUDE = (
    "/* pt-web mirror patch: 资源主机白名单改为镜像源 */\n"
    "const MIRROR_SOURCE_OK=h=>typeof h==='string'&&h.length>0;\n"
    "const MIRROR_ORIGIN_OK=u=>(u.protocol==='https:'||u.protocol==='http:')&&!u.username&&!u.password&&!u.hash;\n"
)

# 上游把源地址钉死为 https + 无端口 + 天翼云域名；镜像需允许 http 与自定义端口
ORIGIN_STRICT = "u.protocol!=='https:'||u.username||u.password||u.port||u.hash"
ORIGIN_STRICT_N = "node.protocol!=='https:'||node.username||node.password||node.port||node.hash"

HOST_EXPR_CACHE_U = (
    "(u.hostname!=='qd-tjwq-person.tjtele.com'&&!/(^|\\.)(189\\.cn|mini189\\.cn|ctyun\\.cn)$/.test(u.hostname))"
)
HOST_EXPR_CACHE_N = (
    "(node.hostname!=='qd-tjwq-person.tjtele.com'&&!/(^|\\.)(189\\.cn|mini189\\.cn|ctyun\\.cn)$/.test(node.hostname))"
)
HOST_EXPR_VIEW = (
    "!(u.hostname==='qd-tjwq-person.tjtele.com'||/(^|\\.)(189\\.cn|mini189\\.cn|ctyun\\.cn)$/.test(u.hostname))"
)


def patch_cache(text: str) -> tuple[str, list[str]]:
    """cloud-cache.mjs：放行镜像源主机（资源分片与程序包两处），并允许 http/自定义端口。"""
    hits: list[str] = []
    if ORIGIN_STRICT in text:
        text = text.replace(ORIGIN_STRICT, "!MIRROR_ORIGIN_OK(u)")
        hits.append("origin-u")
    if ORIGIN_STRICT_N in text:
        text = text.replace(ORIGIN_STRICT_N, "!MIRROR_ORIGIN_OK(node)")
        hits.append("origin-node")
    for expr, repl in (
        (HOST_EXPR_CACHE_U, "!MIRROR_SOURCE_OK(u.hostname)"),
        (HOST_EXPR_CACHE_N, "!MIRROR_SOURCE_OK(node.hostname)"),
    ):
        if expr in text:
            text = text.replace(expr, repl)
            hits.append(repl)
    if not hits:
        log("warn: cloud-cache.mjs 未匹配到主机白名单，上游可能已改版")
    return ALLOW_PRELUDE + text, hits


def patch_view(text: str) -> tuple[str, list[str]]:
    """cloud-loading-view.mjs：加载立绘地址放行镜像源，并允许 http/自定义端口。"""
    hits: list[str] = []
    if ORIGIN_STRICT in text:
        text = text.replace(ORIGIN_STRICT, "!MIRROR_ORIGIN_OK(u)")
        hits.append("origin-u")
    if HOST_EXPR_VIEW in text:
        text = text.replace(HOST_EXPR_VIEW, "!MIRROR_SOURCE_OK(u.hostname)")
        hits.append("loading-source")
    else:
        log("warn: cloud-loading-view.mjs 未匹配到主机白名单")
    return ALLOW_PRELUDE + text, hits


def patch_sw(text: str) -> tuple[str, list[str]]:
    """cloud-sw.mjs：CSP 收敛到自身；游戏页 pin 改为读 HTML 内嵌 meta。"""
    hits: list[str] = []

    old_csp = (
        "connect-src 'self' https://qd-tjwq-person.tjtele.com https://189.cn https://*.189.cn "
        "https://mini189.cn https://*.mini189.cn https://ctyun.cn https://*.ctyun.cn wss://"
    )
    if old_csp in text:
        text = text.replace(old_csp, "connect-src 'self' wss://")
        hits.append("csp")

    old_page = (
        "const page=await net('/api/cloud-assets/game',{headers:{'X-Bnb2-Asset-Pin':ticket.pin},"
        "redirect:'error',cache:'no-store',signal:AbortSignal.timeout(12000)});\n"
        " if(!page.ok||page.headers.get('X-Bnb2-Asset-Pin')!==ticket.pin)return jump();\n"
        " let html=await page.text(),policy=csp;"
    )
    new_page = (
        "const page=await net('/api/cloud-assets/game',{headers:{'X-Bnb2-Asset-Pin':ticket.pin},"
        "redirect:'error',cache:'no-store',signal:AbortSignal.timeout(12000)});\n"
        " if(!page.ok)return jump();\n"
        " let html=await page.text(),policy=csp;\n"
        " const _pin=/(?:data-bnb2-asset-pin)=\"([0-9a-f]{64})\"/.exec(html);\n"
        " if(!_pin||_pin[1]!==ticket.pin)return jump();"
    )
    if old_page in text:
        text = text.replace(old_page, new_page)
        hits.append("game-pin")
    else:
        log("warn: cloud-sw.mjs 游戏页 pin 校验片段未匹配")

    return text, hits


BAIDU_BLOCK = re.compile(
    r"<script[^>]*hm\.baidu\.com[^>]*>\s*</script>|<script[\s\S]{0,600}?hm\.baidu\.com[\s\S]{0,600}?</script>",
    re.I,
)


def patch_game_html(html: str, pin: str, metrics: str) -> str:
    """游戏主页面：内嵌 pin 与 metrics 指纹，剥离统计脚本。"""
    html = BAIDU_BLOCK.sub("", html)
    head = (
        f'<meta name="bnb2-asset-pin" data-bnb2-asset-pin="{pin}"'
        + (f' data-bnb2-metrics="{metrics}"' if metrics else "")
        + ">"
    )
    if "</head>" in html:
        html = html.replace("</head>", head + "</head>", 1)
    else:
        html = head + html
    return html


def patch_index_html(html: str) -> str:
    return BAIDU_BLOCK.sub("", html)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("usage: patch_frontend.py <mirror_dir> <pin> [metrics_sha]", file=sys.stderr)
        return 1
    root = pathlib.Path(argv[1])
    pin = argv[2]
    metrics = argv[3] if len(argv) > 3 else ""
    report: dict[str, list[str]] = {}

    for name, fn in (("cloud-cache.mjs", patch_cache), ("cloud-loading-view.mjs", patch_view)):
        f = root / name
        if not f.exists():
            report[name] = ["missing"]
            continue
        text, hits = fn(f.read_text("utf-8"))
        f.write_text(text, "utf-8")
        report[name] = hits

    sw = root / "cloud-sw.mjs"
    if sw.exists():
        text, hits = patch_sw(sw.read_text("utf-8"))
        sw.write_text(text, "utf-8")
        report["cloud-sw.mjs"] = hits

    idx = root / "index.html"
    if idx.exists():
        idx.write_text(patch_index_html(idx.read_text("utf-8")), "utf-8")
        report["index.html"] = ["strip-metrics"]

    game = root / "api/cloud-assets/game"
    if game.exists():
        game.write_text(patch_game_html(game.read_text("utf-8"), pin, metrics), "utf-8")
        report["api/cloud-assets/game"] = ["inject-pin"]

    bad = [k for k, v in report.items() if not v or v == ["missing"]]
    for k, v in report.items():
        log(f"{k}: {v}")
    if bad:
        log(f"FATAL 关键文件未命中 patch: {bad}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
