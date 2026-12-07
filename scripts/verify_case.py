#!/usr/bin/env python
"""用真实案件的实际申报项，反向校验分类表数据的完整性与准确性。

这既是数据质检，也是金标集的构建工具：
- 命中 → 把编号回填进案件文件（activation：真实编号 → 可复核证据）
- 未命中 → 要么该类的分类表还没跑，要么 OCR 有漏/错，必须查清

用法：
    python scripts/verify_case.py --case data/cases/C001-quanxingdun/case.json
    python scripts/verify_case.py --case ... --write     # 回填 code
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tm_agent import catalog, db  # noqa: E402


def norm(s: str) -> str:
    return s.replace(" ", "").replace("\u3000", "").strip()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    path = Path(args.case)
    case = json.loads(path.read_text(encoding="utf-8"))
    conn = db.connect()

    total = hit = 0
    missing_by_class: dict[int, list[str]] = {}

    print(f"案件 {case['case_id']}  {case['target_name']}  ({case.get('app_no','')})")
    print()

    for filing in case["filings"]:
        cls = filing["class_no"]
        rows = conn.execute(
            "SELECT COUNT(*) FROM catalog_item WHERE class_no=?", (cls,)
        ).fetchone()[0]
        print(f"--- 第 {cls} 类（库中 {rows} 条）---")
        if rows == 0:
            print("  该类尚未入库，跳过校验")
            missing_by_class[cls] = [i["name"] for i in filing["items"]]
            total += len(filing["items"])
            print()
            continue

        for item in filing["items"]:
            total += 1
            rows = conn.execute(
                "SELECT code, name, group_no FROM catalog_item "
                "WHERE class_no=? AND name=? ORDER BY group_no",
                (cls, norm(item["name"])),
            ).fetchall()
            if not rows:
                # 退化匹配：去掉括号内容后再比
                base = norm(item["name"]).split("（")[0]
                rows = conn.execute(
                    "SELECT code, name, group_no FROM catalog_item "
                    "WHERE class_no=? AND name LIKE ? ORDER BY group_no",
                    (cls, f"{base}%"),
                ).fetchall()
            if rows:
                hit += 1
                groups = "、".join(r["group_no"] for r in rows)
                mark = "精确" if norm(rows[0]["name"]) == norm(item["name"]) else "模糊"
                if len(rows) > 1:
                    mark += f"，跨 {len(rows)} 个类似群"
                print(f"  ✅ {rows[0]['code']}  {rows[0]['name']}  "
                      f"[{groups}]  ({mark})")
                if args.write:
                    item["code"] = rows[0]["code"]
                continue

            # 第二态：区分表外可接受名称——合法可申报，但没有六位编号
            extra = conn.execute(
                "SELECT name, group_no, five_party FROM catalog_extra "
                "WHERE class_no=? AND name=?",
                (cls, norm(item["name"])),
            ).fetchone()
            if extra:
                hit += 1
                fp = "五方共同接受" if extra["five_party"] else "非五方"
                print(f"  ✅ （无编码） {extra['name']}  [{extra['group_no']}]  "
                      f"(表外可接受 · {fp})")
                continue

            print(f"  ❌ 未命中：{item['name']}  [{item.get('group_no','?')}]")
            missing_by_class.setdefault(cls, []).append(item["name"])
        print()

    conn.close()

    print(f"合计 {total} 项，命中 {hit} 项，未命中 {total - hit} 项")
    if missing_by_class:
        print("未命中明细：")
        for cls, names in missing_by_class.items():
            print(f"  第 {cls} 类：{len(names)} 项")
            for n in names:
                print(f"    - {n}")

    if args.write:
        path.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已回填编号 → {path}")


if __name__ == "__main__":
    main()
