#!/usr/bin/env python
"""从目录页（PDF 3-25）生成全 45 类的权威群组表。

目录页每行由三段构成：
    群组号（x≈244） | 群组名（x≈335） | 该类在正文中的页码（x≈1600）

群组名的 OCR 可信度远高于正文：目录是稀疏排版，行间留白大，不会被条带横切。
正文里的群组标题是加粗小字，容易被读成「个」「簿」「圳名工次单」这类碎片，
所以群组名一律以本文件为准，不从正文取。

用法：
    python scripts/build_groups.py --dir data/pages/toc --out data/catalog/groups_override.json
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

GROUP_CODE = re.compile(r"^#?(\d{4})$")
CLASS_HEAD = re.compile(r"^第([一二三四五六七八九十]+)类$")

CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8,
          "九": 9, "十": 10, "十一": 11, "十二": 12, "十三": 13, "十四": 14,
          "十五": 15, "十六": 16, "十七": 17, "十八": 18, "十九": 19, "二十": 20}

# 目录里群组名的横向区间：排除左侧群组号列与右侧页码列
NAME_X_MIN, NAME_X_MAX = 300, 1400
CODE_X_MAX = 300


def cn_to_int(s: str) -> int | None:
    s = s.strip()
    if s in CN_NUM:
        return CN_NUM[s]
    if s.startswith("二十") and s[2:] in CN_NUM:
        return 20 + CN_NUM[s[2:]]
    if s.startswith("三十") and s[2:] in CN_NUM:
        return 30 + CN_NUM[s[2:]]
    if s == "三十":
        return 30
    if s.startswith("四十") and s[2:] in CN_NUM:
        return 40 + CN_NUM[s[2:]]
    if s == "四十":
        return 40
    if s.startswith("十") and len(s) > 1 and s[1:] in CN_NUM:
        return 10 + CN_NUM[s[1:]]
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="data/pages/toc")
    ap.add_argument("--out", default="data/catalog/groups_override.json")
    args = ap.parse_args()

    pages = sorted(Path(args.dir).glob("ocr-tiled-p*.json"))
    if not pages:
        raise SystemExit(f"{args.dir} 下没有 OCR 结果")

    cur_class: int | None = None
    result: dict[int, list[dict]] = defaultdict(list)

    for f in pages:
        data = json.loads(f.read_text(encoding="utf-8"))
        lines = sorted(data["lines"], key=lambda x: (x["box"][1], x["box"][0]))

        # 按 y 聚成「行」：目录里 群组号 / 群组名 / 页码 三项必然落在同一 y 上
        rows: list[list[dict]] = []
        for it in lines:
            if rows and abs(it["box"][1] - rows[-1][0]["box"][1]) <= 25:
                rows[-1].append(it)
            else:
                rows.append([it])

        for row in rows:
            row.sort(key=lambda x: x["box"][0])

            # 类别切换：行内出现「第X类」
            head = None
            for it in row:
                hm = re.match(r"^第([一二三四五六七八九十]+)类", it["text"].strip())
                if hm and cn_to_int(hm.group(1)):
                    head = cn_to_int(hm.group(1))
                    break
            if head:
                cur_class = head
                continue
            if cur_class is None:
                continue

            # 行内取群组号（左列）
            code_line = None
            for it in row:
                if it["box"][0] < CODE_X_MAX:
                    if GROUP_CODE.match(it["text"].strip()) or \
                            re.match(r"^#?\s*\d{4}(?=\D)", it["text"].strip()):
                        code_line = it
                        break
            if code_line is None:
                continue

            raw = code_line["text"].strip()
            cm = re.search(r"(\d{4})", raw)
            code4 = cm.group(1)
            name = raw[cm.end():].strip(" ：:·")

            if not name:
                # 同一行中间列的名称
                for it in row:
                    t = it["text"].strip()
                    x = it["box"][0]
                    if NAME_X_MIN <= x <= NAME_X_MAX and t and not t.isdigit():
                        name = t
                        break

            result[cur_class].append({"group_no": code4, "group_name": name})

    out: dict[str, object] = {
        "_note": "由目录页（PDF 3-25）解析生成，全 45 类权威群组表；不要手工改，改就改 build_groups.py",
        "_source": "目录页 OCR，strips=8 overlap=0.35",
    }
    total = 0
    for cls in sorted(result):
        rows = [r for r in result[cls] if r["group_name"]]
        # 去重：同一类里群组号唯一
        seen: dict[str, dict] = {}
        for r in rows:
            seen.setdefault(r["group_no"], r)
        out[str(cls)] = list(seen.values())
        total += len(seen)

    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1),
                              encoding="utf-8")

    print(f"{args.out}")
    print(f"解析 {len(result)} 个类，共 {total} 个群组")
    for cls in sorted(result)[:3] + sorted(result)[-3:]:
        rows = out[str(cls)]
        print(f"  {cls} 类 {len(rows)} 组："
              + "、".join(f"{r['group_no']}{r['group_name']}" for r in rows[:4]))


if __name__ == "__main__":
    main()
