#!/usr/bin/env python
"""把人工核实过的补丁回灌进库。

分类表是 OCR 出来的，必然有漏行；只要用真实案件或官网查询发现了漏项，
就把它写进 data/catalog/patches.json，再由本脚本落库。
这样下次重跑 OCR、重建某类时，补丁不会被冲掉。

带 code 的进 catalog_item（标准名称），不带 code 的进 catalog_extra（表外可接受名称）。

用法：
    python scripts/apply_patches.py
    python scripts/apply_patches.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tm_agent import db  # noqa: E402
from tm_agent.config import EDITION  # noqa: E402

PATCHES = ROOT / "data" / "catalog" / "patches.json"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patches", default=str(PATCHES))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    data = json.loads(Path(args.patches).read_text(encoding="utf-8"))
    conn = db.connect()
    conn.executescript(db.SCHEMA)          # 确保 catalog_extra 表存在

    n_std = n_extra = 0
    for it in data["items"]:
        kind = it.get("kind") or ("standard" if it.get("code") else "extra")
        if kind == "standard":
            sql = """
            INSERT INTO catalog_item(code, name, class_no, group_no, tags, edition,
                                     status, source_page, raw)
            VALUES(?,?,?,?, '', ?, 'valid', NULL, ?)
            ON CONFLICT(code, name) DO UPDATE SET
                class_no = excluded.class_no,
                group_no = excluded.group_no,
                raw      = excluded.raw
            """
            values = (it["code"], it["name"], int(it["class_no"]),
                      str(it["group_no"]), EDITION, f"patch: {it.get('source','')}")
            n_std += 1
        else:
            sql = """
            INSERT INTO catalog_extra(class_no, group_no, name, five_party, source)
            VALUES(?,?,?,?,?)
            ON CONFLICT(class_no, name) DO UPDATE SET
                group_no   = excluded.group_no,
                five_party = excluded.five_party,
                source     = excluded.source
            """
            values = (int(it["class_no"]), str(it["group_no"]), it["name"],
                      1 if it.get("five_party") else 0, it.get("source", ""))
            n_extra += 1

        print(f"  {'·' if args.dry_run else '+'} {it['class_no']} 类 "
              f"{it.get('code') or '(无编码)':<8} {it['name']}")
        if not args.dry_run:
            conn.execute(sql, values)

    if not args.dry_run:
        conn.commit()
    conn.close()
    print(f"标准项补丁 {n_std} 条，表外名称 {n_extra} 条"
          + ("（未落库）" if args.dry_run else "已落库"))


if __name__ == "__main__":
    main()
