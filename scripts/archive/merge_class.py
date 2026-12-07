#!/usr/bin/env python
"""合并两套 OCR 参数各自解析出的同一类结果。

为什么需要它：
    单次横切扫描有盲区，且盲区随条带数变化。
    strips=8/overlap=0.35 能拿到 3504 的「心理测试350090」，但丢了 3501 的三条；
    strips=4/overlap=0.35 反之。两边都「没有报错」——这是最危险的地方。

为什么不在文字行层面合并：
    同一物理行在两套参数下可能被切成不同数量的 box，行级并集会把碎片全留下，
    进而拼出「医疗转诊的行政服务为商业或广告目的汇编信息索弓【」这类脏名。

条目层面的合并是安全的，因为每个条目都由六位编号锚定：
同一编号在两套结果里出现即是同一条，名称取更完整的那一份。
名称互相矛盾时不做取舍，挂进 conflicts 交人工裁定。

用法：
    python scripts/merge_class.py --a data/catalog/class35.a.json \
        --b data/catalog/class35.b.json --out data/catalog/class35.json
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path


def looks_broken(name: str) -> bool:
    """被截断或粘连的名称特征：含数字、含中文逗号、长度不足。"""
    return bool(re.search(r"\d", name)) or "，" in name or len(name) < 2


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    a = json.loads(Path(args.a).read_text(encoding="utf-8"))
    b = json.loads(Path(args.b).read_text(encoding="utf-8"))

    # code -> {"names": {name: set(来源)}, "groups": {group}} 
    pool: dict[str, dict] = defaultdict(lambda: {"names": defaultdict(set), "groups": set()})
    for tag, data in (("a", a), ("b", b)):
        for it in data.get("items", []):
            code = str(it["code"])
            pool[code]["names"][it["name"]].add(tag)
            pool[code]["groups"].add(str(it["group_no"]))

    items: list[dict] = []
    conflicts: list[dict] = []
    for code, info in pool.items():
        names = list(info["names"].keys())
        good = [n for n in names if not looks_broken(n)]
        keep = good if good else [max(names, key=len)]

        if len(set(keep)) > 1:
            conflicts.append({
                "code": code,
                "kind": "name",
                "candidates": [
                    {"name": n, "from": sorted(info["names"][n])} for n in names
                ],
                "note": "两套扫描都给出了名称但互不相同，需对照原页裁定",
            })

        groups = info["groups"]
        if len(groups) > 1:
            conflicts.append({
                "code": code,
                "kind": "group",
                "candidates": [{"group_no": g} for g in sorted(groups)],
                "note": "两套扫描把同一编号分到不同群组，需对照原页裁定",
            })
        group_no = sorted(groups)[0]

        for n in keep:
            items.append({"code": code, "name": n, "group_no": group_no,
                          "class_no": a.get("class_no") or b.get("class_no")})

    items.sort(key=lambda x: (x["group_no"].lstrip("#"), x["code"], x["name"]))

    groups = a.get("groups") or b.get("groups") or []
    unassigned = sorted(set(a.get("unassigned", [])) | set(b.get("unassigned", [])))

    by_group: dict[str, int] = defaultdict(int)
    for it in items:
        by_group[it["group_no"]] += 1

    out = {
        "class_no": a.get("class_no") or b.get("class_no"),
        "edition": a.get("edition"),
        "groups": groups,
        "items": items,
        "conflicts": conflicts,
        "unassigned": unassigned,
        "stats": {
            "source_a": str(args.a),
            "source_b": str(args.b),
            "items_a": len(a.get("items", [])),
            "items_b": len(b.get("items", [])),
            "items_merged": len(items),
            "only_in_a": sorted(set(i["code"] for i in a.get("items", []))
                                - set(i["code"] for i in b.get("items", []))),
            "only_in_b": sorted(set(i["code"] for i in b.get("items", []))
                                - set(i["code"] for i in a.get("items", []))),
            "by_group": dict(by_group),
        },
    }
    Path(args.out).write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"{args.out}")
    print(f"A {len(a.get('items', []))} 条 / B {len(b.get('items', []))} 条 → 合并 {len(items)} 条")
    print(f"仅 A 有 {len(out['stats']['only_in_a'])} 条，仅 B 有 {len(out['stats']['only_in_b'])} 条")
    for g in sorted(by_group):
        print(f"  {g:<6} {by_group[g]:>3} 条")
    print(f"冲突 {len(conflicts)} 处")


if __name__ == "__main__":
    main()
