"""分类表导入与查询。

这一层是未来工具层（ncl_get_groups / ncl_get_items / ncl_check_item）的底座：
Agent 通过这里拿编号，而不是让模型自己生成。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Iterable, Sequence

from . import db
from .config import CATALOG_DIR, EDITION, PAGE_OFFSET


def load_class_index(conn) -> int:
    """导入 45 个大类的起始页索引（data/catalog/class_index.json）。"""
    data = json.loads((CATALOG_DIR / "class_index.json").read_text(encoding="utf-8"))
    now = datetime.now().isoformat(timespec="seconds")
    n = 0
    for row in data["classes"]:
        page = int(row["catalog_page"])
        conn.execute(
            """
            INSERT INTO catalog_class(class_no, short_name, catalog_page, pdf_page, loaded_at)
            VALUES(?,?,?,?,?)
            ON CONFLICT(class_no) DO UPDATE SET
                short_name   = excluded.short_name,
                catalog_page = excluded.catalog_page,
                pdf_page     = excluded.pdf_page,
                loaded_at    = excluded.loaded_at
            """,
            (int(row["class_no"]), row.get("short_name"), page, page + PAGE_OFFSET, now),
        )
        n += 1
    conn.execute(
        "INSERT INTO meta(key,value) VALUES('edition',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (EDITION,),
    )
    conn.commit()
    return n


def upsert_groups(conn, rows: Iterable[dict], class_no: int | None = None,
                  source_page: int | None = None) -> int:
    """rows: {group_no, group_name} 或 {class_no, group_no, group_name}"""
    n = 0
    for r in rows:
        group_no = str(r["group_no"])
        cls = int(r.get("class_no", class_no))
        conn.execute(
            """
            INSERT INTO catalog_group(class_no, group_no, group_name, is_valid, source_page)
            VALUES(?,?,?,?,?)
            ON CONFLICT(class_no, group_no) DO UPDATE SET
                group_name  = excluded.group_name,
                is_valid    = excluded.is_valid,
                source_page = excluded.source_page
            """,
            (cls, group_no, r.get("group_name"),
             0 if group_no.startswith("#") else 1, source_page),
        )
        n += 1
    conn.commit()
    return n


def upsert_items(conn, rows: Sequence[dict], edition: str = EDITION) -> int:
    """rows: {code, name, class_no, group_no, tags?, status?, source_page?, raw?}"""
    n = 0
    for r in rows:
        conn.execute(
            """
            INSERT INTO catalog_item(code, name, class_no, group_no, tags, edition,
                                     status, source_page, raw)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(code, name) DO UPDATE SET
                class_no    = excluded.class_no,
                group_no    = excluded.group_no,
                tags        = excluded.tags,
                edition     = excluded.edition,
                status      = excluded.status,
                source_page = excluded.source_page,
                raw         = excluded.raw
            """,
            (r["code"], r["name"], int(r["class_no"]), str(r["group_no"]),
             r.get("tags", ""), edition, r.get("status", "valid"),
             r.get("source_page"), r.get("raw", "")),
        )
        n += 1
    conn.commit()
    return n


def get_groups(conn, class_no: int) -> list[dict]:
    rows = conn.execute(
        "SELECT group_no, group_name, is_valid FROM catalog_group "
        "WHERE class_no=? ORDER BY group_no",
        (class_no,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_items(conn, class_no: int, group_no: str) -> list[dict]:
    rows = conn.execute(
        "SELECT code, name, tags, status FROM catalog_item "
        "WHERE class_no=? AND group_no=? ORDER BY code",
        (class_no, group_no),
    ).fetchall()
    return [dict(r) for r in rows]


def check_item(conn, code: str) -> list[dict]:
    """编号是否合法。返回空列表表示库中不存在——调用方应视为幻觉。

    区分表存在「同码异名」，一个编号可能对应多条名称，故返回列表。
    """
    rows = conn.execute(
        "SELECT code, name, class_no, group_no, tags, edition, status "
        "FROM catalog_item WHERE code=? ORDER BY name",
        (str(code).strip(),),
    ).fetchall()
    return [dict(r) for r in rows]


def search_name(conn, keyword: str, class_no: int | None = None,
                limit: int = 30) -> list[dict]:
    """按关键词模糊检索项目，同时覆盖标准名称与表外可接受名称。

    排序规则：完全相等 → 以关键词开头 → 包含。同类内按群组、编码排。
    返回的每条带 kind 字段：standard（有编码）/ extra（无编码）。
    """
    kw = str(keyword).strip().replace(" ", "")
    if not kw:
        return []
    like = f"%{kw}%"
    cond = "AND class_no=?" if class_no is not None else ""
    args_std: tuple = (like, like, kw) + ((class_no,) if class_no is not None else ())
    std = conn.execute(
        f"""
        SELECT code, name, class_no, group_no, five_party, item_type, 'standard' AS kind
        FROM catalog_item
        WHERE name LIKE ? {cond}
        ORDER BY
            CASE WHEN name = ? THEN 0 WHEN name LIKE ? THEN 1 ELSE 2 END,
            class_no, group_no, code
        LIMIT ?
        """,
        (like, *((class_no,) if class_no is not None else ()), kw, f"{kw}%", limit),
    ).fetchall()

    ex = conn.execute(
        f"""
        SELECT NULL AS code, name, class_no, group_no, five_party,
               '表外可接受' AS item_type, 'extra' AS kind
        FROM catalog_extra
        WHERE name LIKE ? {cond}
        ORDER BY
            CASE WHEN name = ? THEN 0 WHEN name LIKE ? THEN 1 ELSE 2 END,
            class_no, group_no
        LIMIT ?
        """,
        (like, *((class_no,) if class_no is not None else ()), kw, f"{kw}%", limit),
    ).fetchall()

    merged = [dict(r) for r in std] + [dict(r) for r in ex]
    rank = lambda n: 0 if n == kw else (1 if n.startswith(kw) else 2)
    merged.sort(key=lambda r: (rank(r["name"]), r["class_no"], r["group_no"],
                               r["code"] or "~"))

    # 整串没命中时退化：用更短的前缀再找一次，给 Agent 一个可纠错的台阶。
    # cut 必须严格小于当前长度，否则会原地递归。
    if not merged:
        for cut in sorted({len(kw) - 1, 4, 3, 2}, reverse=True):
            if 2 <= cut < len(kw):
                sub = search_name(conn, kw[:cut], class_no=class_no, limit=limit)
                if sub:
                    return sub
    return merged[:limit]


def validate_names(conn, names: Sequence[str], class_no: int | None = None) -> list[dict]:
    """批量核验一组项目名称，返回每项的三态结论。

    这是 Critic 的核心校验：Agent 写出来的每一个项目名，都要能在这里找到归宿。
    """
    out: list[dict] = []
    for raw in names:
        name = str(raw).strip().replace(" ", "")
        cond = "AND class_no=?" if class_no is not None else ""
        extra_args = (class_no,) if class_no is not None else ()

        rows = conn.execute(
            f"""SELECT code, name, class_no, group_no, five_party FROM catalog_item
                WHERE name=? {cond} ORDER BY group_no""",
            (name, *extra_args),
        ).fetchall()
        if rows:
            out.append({
                "input": raw, "verdict": "standard",
                "code": rows[0]["code"],
                "name": rows[0]["name"],
                "classes": sorted({r["class_no"] for r in rows}),
                "groups": sorted({r["group_no"] for r in rows}),
                "five_party": bool(rows[0]["five_party"]),
            })
            continue

        ex = conn.execute(
            f"""SELECT name, class_no, group_no, five_party FROM catalog_extra
                WHERE name=? {cond} ORDER BY group_no""",
            (name, *extra_args),
        ).fetchall()
        if ex:
            out.append({
                "input": raw, "verdict": "extra",
                "code": None,
                "name": ex[0]["name"],
                "classes": sorted({r["class_no"] for r in ex}),
                "groups": sorted({r["group_no"] for r in ex}),
                "five_party": bool(ex[0]["five_party"]),
            })
            continue

        # 没命中时给近似建议，帮 Agent 自我修正
        close = search_name(conn, name, class_no=class_no, limit=3)
        out.append({
            "input": raw, "verdict": "unknown", "code": None, "name": None,
            "classes": [], "groups": [],
            "suggestions": [f"{c['name']}（{c['class_no']}类/{c['group_no']}）"
                            for c in close],
        })
    return out


def class_brief(conn, class_no: int, samples_per_group: int = 3) -> dict:
    """一类的画像：官方名称 + 各类似群及代表项目。

    route 层靠这个上下文判断「客户这段业务属于哪类」，所以它必须是查出来的，
    不能是模型记忆里的分类常识。samples_per_group 控制上下文体积。
    """
    head = conn.execute(
        "SELECT class_no, short_name, official_name FROM catalog_class WHERE class_no=?",
        (class_no,),
    ).fetchone()
    groups = conn.execute(
        """
        SELECT g.group_no, g.group_name,
               (SELECT COUNT(*) FROM catalog_item i
                 WHERE i.class_no=g.class_no AND i.group_no=g.group_no) AS cnt
        FROM catalog_group g
        WHERE g.class_no=?
        ORDER BY g.group_no
        """,
        (class_no,),
    ).fetchall()

    out_groups = []
    for g in groups:
        samples = [
            r["name"] for r in conn.execute(
                """SELECT name FROM catalog_item
                   WHERE class_no=? AND group_no=?
                   ORDER BY five_party DESC, code LIMIT ?""",
                (class_no, g["group_no"], samples_per_group),
            )
        ]
        out_groups.append({
            "group_no": g["group_no"],
            "group_name": g["group_name"] or "",
            "count": g["cnt"],
            "samples": samples,
        })

    return {
        "class_no": class_no,
        "official_name": (head["official_name"] if head else "") or "",
        "short_name": (head["short_name"] if head else "") or "",
        "groups": out_groups,
    }


def build_route_context(conn, class_nos: Sequence[int] | None = None,
                        samples_per_group: int = 3) -> str:
    """拼 route 层要吃的上下文文本。

    分两级，防止上下文爆炸：
    - 不给类：只给「类号 + 类名 + 群组名」，够做粗筛（约 8k 字）
    - 给类：这些类额外带每组样本项，够做细判
    """
    nums = list(class_nos) if class_nos else [
        r["class_no"] for r in conn.execute(
            "SELECT class_no FROM catalog_class ORDER BY class_no")
    ]
    detail = set(int(n) for n in class_nos) if class_nos else set()
    lines = ["# 类似商品和服务区分表（NCL13-2026）类别摘要",
             "# 格式：类号 类名 | 类似群号 群名 | 代表项目", ""]
    for n in nums:
        b = class_brief(conn, int(n),
                        samples_per_group=samples_per_group if int(n) in detail else 0)
        lines.append(f"## 第 {b['class_no']} 类 {b['short_name'] or b['official_name']}")
        if b["official_name"] and b["official_name"] != b["short_name"]:
            lines.append(f"  官方全称：{b['official_name']}")
        for g in b["groups"]:
            head = f"- {g['group_no']} {g['group_name']}（{g['count']} 项）"
            if g["samples"]:
                head += " 例：" + "、".join(g["samples"])
            lines.append(head)
        lines.append("")
    return "\n".join(lines)


def stats(conn) -> dict:
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    return {
        "classes": q("SELECT COUNT(*) FROM catalog_class"),
        "groups": q("SELECT COUNT(*) FROM catalog_group"),
        "items": q("SELECT COUNT(*) FROM catalog_item"),
        "classes_with_items": q(
            "SELECT COUNT(DISTINCT class_no) FROM catalog_item WHERE edition=?",
            EDITION,
        ),
        "edition": EDITION,
    }
