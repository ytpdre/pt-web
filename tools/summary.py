#!/usr/bin/env python3
"""把构建事实写入 GitHub Actions job summary。"""
from __future__ import annotations

import json
import os
import pathlib

OUT = pathlib.Path("out/summary.md")


def main() -> int:
    tag = os.environ.get("TAG", "")
    pin = os.environ.get("PIN", "")
    lines = ["### pt-web 镜像构建", ""]
    if tag:
        lines.append(f"- 资源版本：`{tag}`")
    if pin:
        lines.append(f"- manifest SHA-256：`{pin}`")

    idx = pathlib.Path("out/release-index.json")
    if idx.exists():
        rows = json.loads(idx.read_text("utf-8"))
        lines += ["", "| 资产 | 字节 | SHA-256 |", "| --- | --- | --- |"]
        for row in rows:
            lines.append(f"| {row['name']} | {row['bytes']} | `{row['sha256'][:16]}…` |")

    idx_path = pathlib.Path("out/shell-index.json")
    if idx_path.exists():
        recs = json.loads(idx_path.read_text("utf-8"))["records"]
        total = sum(r.get("bytes", 0) for r in recs)
        lines += ["", f"- 站点壳对象：{len(recs)} 个，共 {total} 字节"]

    text = "\n".join(lines) + "\n"
    OUT.write_text(text, encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
