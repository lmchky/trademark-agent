#!/usr/bin/env python
"""把 OCR 结果解析成结构化分类表数据（构建期工具）。

三条经验教训决定了当前实现：
1. 条目是连续段落，换行会把「名称」和「编号」拆到两行 → 以六位编号为锚点反切，不能按行解析。
2. 群组标题是加粗小字号，OCR 时名字经常丢 → 群组名不从正文取，改从权威表
   data/catalog/groups_override.json 取；正文只负责识别 4 位群组码作分段依据。
3. 整页 OCR 会静默漏行 → 输入必须是分条/分格 OCR 的结果（ocr_tiled.py）。

用法：
    python scripts/build_class.py --class 35 --pages 234-236
"""

from __future__ import annotations

import argparse
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

CODE_RE = re.compile(r"C?\d{6}")
# 群组码是 4 位，且后面不能紧跟数字——否则 350611 这类六位条目编号会被误判为群组标题
GROUP_CODE_RE = re.compile(r"^(#?)(\d{4})(?!\d)")
SEP = "，,、；;。:： \u3000"

HEADER_HINTS = ("类似商品和服务区分表", "基于尼斯分类")


def clean_name(s: str) -> str:
    return s.strip().strip(SEP).strip()


def strip_group_name(text: str, group_name: str) -> str:
    """标题名可能粘在正文首条前面，按相似度把它剥掉。"""
    if not group_name:
        return text
    n = len(group_name)
    head = text[: n + 2]
    if head.startswith(group_name):
        return text[len(group_name):]
    # OCR 偶尔错一两个字，前 n 个字符相似度够高就视为标题名
    if len(head) >= n and SequenceMatcher(None, head[:n], group_name).ratio() >= 0.6:
        return text[n:]
    return text


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--class", dest="cls", type=int, required=True)
    ap.add_argument("--pages", required=True, help="OCR 的 PDF 页码，如 234-236")
    ap.add_argument("--dir", default="data/pages")
    ap.add_argument("--prefix", default="ocr-tiled-",
                    help="OCR 文件名前缀；整页结果为 ocr-，分条结果为 ocr-tiled-")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    overrides = json.loads(
        (Path("data/catalog") / "groups_override.json").read_text(encoding="utf-8")
    )
    groups_meta: list[dict] = overrides.get(str(args.cls), [])
    name_by_code = {g["group_no"].lstrip("#"): g["group_name"] for g in groups_meta}
    valid_codes = {g["group_no"].lstrip("#") for g in groups_meta}

    pages: list[int] = []
    for part in args.pages.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            pages.extend(range(int(a), int(b) + 1))
        else:
            pages.append(int(part))

    items: list[dict] = []
    seen: dict[str, str] = {}
    conflicts: list[dict] = []
    unassigned: list[str] = []
    cur_group: str | None = None
    buf: list[str] = []
    expect_group_name = False

    def flush() -> None:
        nonlocal buf
        if cur_group and buf:
            text = "".join(buf)
            cursor = 0
            for m in CODE_RE.finditer(text):
                name = clean_name(text[cursor:m.start()])
                code = m.group(0)
                cursor = m.end()
                if not name:
                    continue
                tags = "※" if name.startswith("※") else ""
                name = name.lstrip("※").strip()
                if not name:
                    continue
                if code in seen:
                    if seen[code] != name:
                        conflicts.append({"code": code, "first": seen[code],
                                          "dup": name, "group": cur_group})
                    continue
                seen[code] = name
                items.append({
                    "code": code, "name": name, "class_no": args.cls,
                    "group_no": cur_group, "tags": tags,
                })
        buf = []

    for p in pages:
        f = Path(args.dir) / f"{args.prefix}p{p:03d}.json"
        if not f.exists() and args.prefix != "ocr-":
            f = Path(args.dir) / f"ocr-p{p:03d}.json"
        if not f.exists():
            print(f"缺少 OCR 结果：{f}")
            continue
        lines = json.loads(f.read_text(encoding="utf-8"))["lines"]

        for ln in lines:
            text = ln["text"].strip()
            y = ln["box"][1]
            if not text or y < 200:
                continue
            if any(h in text for h in HEADER_HINTS):
                continue

            m = GROUP_CODE_RE.match(text)
            if m and m.group(2) in valid_codes:
                flush()
                cur_group = ("#" if m.group(1) else "") + m.group(2)
                rest = strip_group_name(text[m.end():], name_by_code.get(m.group(2), ""))
                if rest.strip():
                    buf.append(rest)
                    expect_group_name = False
                else:
                    expect_group_name = True
                continue

            # 标题名被 OCR 拆成独立一行时，跳过它，别让它粘到第一条名称上
            if expect_group_name:
                expect_group_name = False
                gname = name_by_code.get((cur_group or "").lstrip("#"), "")
                compact = text.replace(" ", "").replace("\u3000", "")
                if gname and (compact == gname
                              or SequenceMatcher(None, compact[:len(gname)], gname).ratio() >= 0.7):
                    continue

            if cur_group is None:
                unassigned.append(text)
                continue
            buf.append(text)

        flush()

    out = Path(args.out) if args.out else Path("data/catalog") / f"class{args.cls}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "class_no": args.cls,
        "pages": pages,
        "groups": groups_meta,
        "items": items,
        "conflicts": conflicts,
        "unassigned": unassigned,
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"{out}")
    print(f"群组 {len(groups_meta)} 个，条目 {len(items)} 条，冲突 {len(conflicts)} 处，"
          f"未归属行 {len(unassigned)} 行")
    for g in groups_meta:
        n = sum(1 for i in items if i["group_no"] == g["group_no"])
        print(f"  {g['group_no']:<6} {g['group_name']:<14} {n:>3} 条")
    for c in conflicts:
        print(f"  冲突 {c['code']}: {c['first']} / {c['dup']}  [{c['group']}]")


if __name__ == "__main__":
    main()
