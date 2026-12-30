# pt-web — BnB（bnb.mapleup.cn）网页版离线镜像

把 `https://bnb.mapleup.cn/` 的网页版及其全部运行资源做成可离线、可自托管的镜像。
全部抓取、校验、打包、发布由 GitHub Actions 完成，仓库本身不保存大文件；资源包以 Release 资产形式分发。

- GitHub Pages 在线前端（可直接开局）：`https://ytpdre.github.io/pt-web/`
- GitHub 仓库：`https://github.com/ytpdre/pt-web`
- AtomGit 主镜像（国内直连，**主要调用**）：`https://atomgit.com/aztcd/pt-web`
- GitHub CDN 加速：`https://v6.gh-proxy.com/https://github.com/ytpdre/pt-web/...`

## 在线直出（GitHub Pages）

`https://ytpdre.github.io/pt-web/` 不只是下载门户，它本身就是能直接开局的游戏前端，无需下载离线包：

- 页面壳、静态 API、资源包分片全部同源托管在 Pages；浏览器端不再请求上游 OSS、第三方 CDN 或 gh-proxy，因此没有跨域问题。
- 资源包按 64 MiB 切成 `assets/pack/pack-<n>.bin`（每片低于 GitHub 100 MB 单文件上限），
  `pack-shim.js` 把落在分片边界上的 `Range` 请求拼接成一个虚拟的 `assets/pack/pack.bin`，
  原有 chunk SHA-256 校验链完全不变。
- 程序包与加载立绘图集同样作为同源静态文件提供：`assets/pack/program.mjs.gz`、`assets/api/loading.bin`。
- 脚本：`tools/patch_online.py`（幂等改造，先由 `out/shell.orig` 恢复原始壳再打补丁）、
  `tools/build_online.py`（生成 `out/dist/pages`）、`tools/check_online.py`（语法、标记、分片连续性、sha256 自检）。

## 上游结构

上游是「极小页面壳 + 分块云资源包 + 独立游戏程序包」的形态：

| 组成 | 上游地址 | 说明 |
| --- | --- | --- |
| 页面壳 | `/`、`/cloud-loading.*`、`/cloud-cache.mjs`、`/cloud-sw.mjs`、`/cloud-loading-view.mjs`、`/cloud-reader.mjs`、字体与立绘 | 约 3 MB，静态文件 |
| 资源包 | `/api/cloud-assets/manifest` + `/api/cloud-assets/source` | 526 个 gzip 分片，按 `offset` 拼成 262,948,449 B 整包 |
| 程序包 | `/api/cloud-assets/program-source` | 7.77 MB gzip，解压后 `app.<sha16>.mjs` 13.43 MB |
| 加载立绘 | `/api/cloud-assets/loading-source` | 10 段拼成 1.44 MB 图集 |
| 游戏页 | `/api/cloud-assets/game` | 需带 `X-Bnb2-Asset-Pin` 头 |

上游把资源地址钉死为天翼云 OBS 临时签名 URL（约 5 分钟过期）、限 https、无端口、域名限定 `*.mini189.cn`。镜像做了三处必要改造：

1. `cloud-cache.mjs` / `cloud-loading-view.mjs`：源地址校验改为放行镜像自身（含 `http` 与自定义端口），主机白名单改为镜像源接口返回的地址。
2. `cloud-sw.mjs`：CSP 由天翼云域名收敛到 `'self'`；游戏页 pin 改为读 HTML 内嵌 `data-bnb2-asset-pin`。
3. `api/cloud-assets/game`：注入 pin 与 metrics 元数据，离线时无需再向上游请求。

## 离线包用法

1. 从 Releases 下载 `pt-web-offline-<tag>.zip`（约 1.5 MB，只含页面壳与工具）。
2. 解压，首次运行 `python fetch_assets.py` 拉取资源包（约 264 MiB，自动多源回退 + SHA-256 校验）。
3. 运行 `python serve.py`（Windows 双击 `start.bat`），浏览器打开 `http://127.0.0.1:8123/`。

`serve.py` 提供 `/api/cloud-assets/{source,program-source,loading-source}` 与 `/data/*`（支持 HTTP 206 Range），
前端因此可以像访问线上一样按分片拉取，VM/无网环境也能跑。可用 `--port` 或 `PORT` 环境变量改端口。

## Release 资产

| 资产 | 用途 |
| --- | --- |
| `pt-web-resources-<pin8>.bnbpack` | 全量资源整包，262,948,449 B |
| `pt-web-program-<sha16>.mjs.gz` / `.mjs` | 游戏程序 gzip 与解压版 |
| `pt-web-loading-<pin8>.bin` | 加载立绘图集 |
| `pt-web-shell-<tag>.zip` | 仅页面壳 |
| `pt-web-offline-<tag>.zip` | 页面壳 + 本地服务器 + 下载器 |

版本 tag 取上游 `manifestSha256` 前 8 位（`v-<pin8>`），上游资源一变即产生新 tag，未变则复用。

## 自动化

`.github/workflows/mirror.yml`：抓壳 → 解析 tag → 抓资源包与程序包（Range 并发 + 逐片校验）→ 构建门户站与离线包 →
静态自检（`node --check`、补丁命中、JSON 合法性）→ 发布 GitHub Release 与 AtomGit Release → 部署 Pages。
每周一定时跑一次，也可 `workflow_dispatch` 手动触发。

资源获取优先级：AtomGit Release（主源）→ `v6.gh-proxy.com` → GitHub Releases 直连。
`pt-web/offline/fetch_assets.py` 与 `assets.json` 内均按此顺序回退。

## 校验口径

- 分片：每片单独 SHA-256，与 manifest 的 `chunks[].sha256` 一致。
- 整包：拼装后 SHA-256 等于 `manifest.sha256`。
- 程序：gzip 包 SHA-256 等于 `programCloud.sha256`，解压后 SHA-256 等于 `programCloud.programSha`。
- 发布：`release-index.json` 记录每个资产的字节数与 SHA-256，Actions 摘要同步展示。

## 说明与边界

- 资源版权归上游与原作者所有，本仓库仅作页面结构与资源的归档镜像，请勿用于商业用途；上游有异议可随时下线。
- 镜像不修改游戏逻辑，只改资源地址获取方式；`cloud-cache.mjs` 等文件保留原始代码，仅插入 `MIRROR_*` 前置声明与白名单替换。
- 上游改版会让补丁失配，`build_site.py` 在关键补丁未命中时直接失败（退出码 3），不会产出半成品。
- 加载图集（`assets/api/loading.bin`）优先按 `loadingIndex` 直连上游分段抓取；上游签名 URL 返回 403 时自动降级到 GitHub / AtomGit Release、jsDelivr `packdata`、线上 Pages 四类镜像源，按整包 SHA-256 校验后复用。该文件缺失时 `build_online.py` 直接失败，`check_online.py` 也会报错，避免线上出现 404。
- 游戏程序内部会探测 `/api/web/v1/health`（同源根路径）。该接口属于上游服务端能力，Pages 静态镜像没有对应后端，因此在浏览器控制台会看到一条 `404 https://ytpdre.github.io/api/web/v1/health`。这是登录/服务探测项，不影响首页、资源包、程序包加载与登录界面呈现；Pages 项目站点作用域限于 `/pt-web/`，Service Worker 无法拦截站点根路径请求，页面级 shim 也拦不住程序内部的封包 fetch，故不做伪造响应。

## 本地构建

```bash
python tools/fetch_shell.py     # 抓页面壳 + api 快照
python tools/fetch_pack.py      # 抓 526 分片 + 程序包（约 250 MiB）
TAG=v-$(python -c "import json;print(json.load(open('out/api/info.json'))['manifestSha256'][:8])") \
  python tools/build_site.py    # 生成 out/dist 门户站与 out/release 资产
```

依赖：Python 3.10+、Node.js 18+（仅静态自检用）。无第三方 Python 包。
