#!/usr/bin/env python
"""补齐 groups_override.json 中缺失的群组名。

build_groups.py 依赖目录页里「第X类」标题来切换类别；标题若被 OCR 漏掉，
整个类的群组名都会丢失。本脚本不走类别归属，直接按「群组号所在行」补名：
在目录页 OCR 里找编号行，取同一 y、右侧列的文字作为群组名。

用法：
    python scripts/fix_group_names.py --toc data/pages/toc \
        --override data/catalog/groups_override.json --xlsx data/knowledge/商品与服务项目-20261204.xlsx
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

import openpyxl

NAME_X_MIN, NAME_X_MAX = 300, 1400


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--toc", default="data/pages/toc")
    ap.add_argument("--override", default="data/catalog/groups_override.json")
    ap.add_argument("--xlsx", default="data/knowledge/商品与服务项目-20261204.xlsx")
    args = ap.parse_args()

    ov_path = Path(args.override)
    ov = json.loads(ov_path.read_text(encoding="utf-8"))

    # 哪些 (类, 群组) 需要补名：以权威表里实际出现的群组为准
    wb = openpyxl.load_workbook(args.xlsx, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    need: dict[str, set[str]] = defaultdict(set)
    for row in ws.iter_rows(min_row=2, values_only=True):
        cls, group = row[0], row[1]
        if cls is None or not group:
            continue
        need[str(int(cls))].add(str(group).strip())
    wb.close()

    have = {cls: {r["group_no"] for r in rows} for cls, rows in ov.items()
            if not cls.startswith("_")}
    missing = {cls: sorted(groups - have.get(cls, set()))
               for cls, groups in need.items()}

    # 目录页里建一张「群组号 -> 同行名称」的索引
    index: dict[str, str] = {}
    for f in sorted(Path(args.toc).glob("ocr-tiled-p*.json")):
        lines = json.loads(f.read_text(encoding="utf-8"))["lines"]
        lines.sort(key=lambda x: (x["box"][1], x["box"][0]))
        for i, it in enumerate(lines):
            t = it["text"].strip()
            m = re.fullmatch(r"#?\s*(\d{4})", t)
            if not m or it["box"][0] >= NAME_X_MIN:
                continue
            code = m.group(1)
            # 名称行可能因 y 相差 1px 而排在编号行前后，两个方向都要看
            for j in list(range(i - 6, i)) + list(range(i + 1, i + 7)):
                if not (0 <= j < len(lines)):
                    continue
                nxt = lines[j]
                if abs(nxt["box"][1] - it["box"][1]) > 25:
                    continue
                if NAME_X_MIN <= nxt["box"][0] <= NAME_X_MAX:
                    txt = nxt["text"].strip()
                    if txt and not txt.isdigit():
                        index.setdefault(code, txt)
                    break

    filled = 0
    for cls, groups in sorted(missing.items()):
        if not groups:
            continue
        rows = ov.setdefault(cls, [])
        for g in groups:
            name = index.get(g, "")
            if name:
                rows.append({"group_no": g, "group_name": name})
                filled += 1
            print(f"  {cls:>2} 类 {g}  {'补：' + name if name else '仍缺'}")

    ov_path.write_text(json.dumps(ov, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"共补 {filled} 个群组名 → {ov_path}")


if __name__ == "__main__":
    main()
