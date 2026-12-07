#!/usr/bin/env python
"""从商标局「商品/服务项目」导出表导入全量分类数据。

这份表是中国商标网 wcjs.sbj.cnipa.gov.cn/gs 页面「下载」按钮导出的原始文件，
六列：国际分类 / 类似群 / 商品/服务项目 / 五方 / 商品编码 / 商品类型。

它取代了此前基于 PDF 的 OCR 路线：
- 有编码的行 → catalog_item（标准名称，可引用六位编号）
- 无编码的行 → catalog_extra（区分表外可接受名称，合法可申报但无编号）

用法：
    python scripts/import_catalog_xlsx.py --xlsx data/knowledge/商品与服务项目-20261204.xlsx
    python scripts/import_catalog_xlsx.py --xlsx ... --dry-run
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tm_agent import db  # noqa: E402
from tm_agent.config import EDITION  # noqa: E402


def clean(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip().replace("\u3000", "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    wb = openpyxl.load_workbook(args.xlsx, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]

    rows = ws.iter_rows(values_only=True)
    header = [clean(c) for c in next(rows)]
    want = ["国际分类", "类似群", "商品/服务项目", "五方", "商品编码", "商品类型"]
    if header[:6] != want:
        raise SystemExit(f"表头不符，期望 {want}，实际 {header[:6]}")

    items: list[tuple] = []
    extras: list[tuple] = []
    by_class: Counter = Counter()
    bad: list[tuple] = []

    for line_no, row in enumerate(rows, start=2):
        cls_s, group, name, five, code, itype = (clean(c) for c in row[:6])
        if not cls_s or not name:
            continue
        try:
            cls = int(cls_s)
        except ValueError:
            bad.append((line_no, row))
            continue
        if not (1 <= cls <= 45) or not group:
            bad.append((line_no, row))
            continue

        five_flag = 1 if five == "是" else 0
        by_class[cls] += 1

        if code:
            items.append((code, name, cls, group, five_flag, itype or "尼斯商品", EDITION))
        else:
            extras.append((cls, group, name, five_flag, "商品与服务项目导出表（无编码）"))

    wb.close()

    print(f"标准项（有编码）{len(items)} 条；表外名称（无编码）{len(extras)} 条")
    print(f"涉及 {len(by_class)} 个类；异常行 {len(bad)} 行")
    for cls in sorted(by_class)[:3] + sorted(by_class)[-3:]:
        print(f"  {cls:>2} 类 {by_class[cls]:>4} 条")
    if bad:
        for line_no, row in bad[:5]:
            print(f"  跳过第 {line_no} 行：{row}")

    if args.dry_run:
        print("（未落库）")
        return

    conn = db.connect()
    conn.executescript(db.SCHEMA)
    # 全量重建：这份表就是权威全集，旧数据一律清掉
    conn.execute("DELETE FROM catalog_item")
    conn.execute("DELETE FROM catalog_extra")

    conn.executemany(
        """
        INSERT INTO catalog_item(code, name, class_no, group_no, five_party,
                                 item_type, tags, edition, status, source_page, raw)
        VALUES(?,?,?,?,?,?, '', ?, 'valid', NULL, '商品与服务项目导出表')
        ON CONFLICT(code, name, group_no) DO UPDATE SET
            class_no   = excluded.class_no,
            five_party = excluded.five_party,
            item_type  = excluded.item_type
        """,
        items,
    )
    conn.executemany(
        """
        INSERT INTO catalog_extra(class_no, group_no, name, five_party, source)
        VALUES(?,?,?,?,?)
        ON CONFLICT(class_no, name, group_no) DO UPDATE SET
            five_party = excluded.five_party
        """,
        extras,
    )
    conn.commit()

    # 群组：编号来自本表（权威），名称来自目录页解析的 groups_override.json
    # （导出表只有群组号、没有群组名）
    import json
    override_path = ROOT / "data" / "catalog" / "groups_override.json"
    names: dict[str, str] = {}
    if override_path.exists():
        ov = json.loads(override_path.read_text(encoding="utf-8"))
        for cls_key, rows in ov.items():
            if cls_key.startswith("_"):
                continue
            for r in rows:
                names[f"{cls_key}:{r['group_no']}"] = r["group_name"]

    pairs = conn.execute(
        "SELECT DISTINCT class_no, group_no FROM catalog_item "
        "UNION SELECT DISTINCT class_no, group_no FROM catalog_extra"
    ).fetchall()
    conn.executemany(
        """
        INSERT INTO catalog_group(class_no, group_no, group_name, is_valid, source_page)
        VALUES(?,?,?,1,NULL)
        ON CONFLICT(class_no, group_no) DO UPDATE SET
            group_name = excluded.group_name
        """,
        [(r[0], r[1], names.get(f"{r[0]}:{r[1]}", "")) for r in pairs],
    )
    conn.commit()

    n_i = conn.execute("SELECT COUNT(*) FROM catalog_item").fetchone()[0]
    n_e = conn.execute("SELECT COUNT(*) FROM catalog_extra").fetchone()[0]
    n_g = conn.execute("SELECT COUNT(*) FROM catalog_group").fetchone()[0]
    n_named = conn.execute(
        "SELECT COUNT(*) FROM catalog_group WHERE group_name <> ''").fetchone()[0]
    n_c = conn.execute("SELECT COUNT(DISTINCT class_no) FROM catalog_item").fetchone()[0]
    conn.close()
    print(f"已入库：标准项 {n_i} 条 / 表外名称 {n_e} 条 / 覆盖 {n_c} 个类")
    print(f"群组 {n_g} 个，其中有名称 {n_named} 个")


if __name__ == "__main__":
    main()
