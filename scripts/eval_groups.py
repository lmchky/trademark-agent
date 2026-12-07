"""群级覆盖：金标项落在哪些群，agent 是否覆盖到同一群。"""
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
conn = sqlite3.connect(ROOT / "data/tm.db")
conn.row_factory = sqlite3.Row


def norm(s: str) -> str:
    return s.replace(" ", "").replace("\u3000", "").replace("（", "(").replace("）", ")").strip()


def groups_of(cls: int, name: str) -> set[str]:
    n = norm(name)
    rows = conn.execute(
        "SELECT group_no FROM catalog_item WHERE class_no=? AND REPLACE(name,' ','')=?",
        (cls, n)).fetchall()
    if not rows:
        base = n.split("(")[0]
        rows = conn.execute(
            "SELECT group_no FROM catalog_item WHERE class_no=? AND name LIKE ?",
            (cls, base + "%")).fetchall()
    return {r["group_no"] for r in rows}


CASES = ["C001", "C002", "C003", "C004", "C005", "C008", "C009"]
SUF = sys.argv[1] if len(sys.argv) > 1 else ""
tot_g = tot_h = 0
for cid in CASES:
    case = json.loads(next((ROOT / "data/cases").glob(f"{cid}*/case.json")).read_text(encoding="utf-8"))
    reg = case.get("gold_labels", {}).get("registered") or {}
    lp = ROOT / f"data/runs/{cid}{SUF}.list.json"
    if not lp.exists() or not reg:
        continue
    pred = {c["class_no"]: c for c in json.loads(lp.read_text(encoding="utf-8"))["result"]["classes"]}
    print(f"### {cid} {case['target_name']}")
    for cls_s, items in sorted(reg.items()):
        cls = int(cls_s)
        gold_groups: set[str] = set()
        unknown = []
        for it in items:
            g = groups_of(cls, it)
            if g:
                gold_groups |= g
            else:
                unknown.append(it)
        pred_groups = ({i["group_no"] for i in pred[cls]["items"]} if cls in pred else set())
        hit = gold_groups & pred_groups
        tot_g += len(gold_groups)
        tot_h += len(hit)
        print(f"  第{cls}类 金标{len(items)}项→{len(gold_groups)}群 {sorted(gold_groups)} | "
              f"判出{len(pred_groups)}群 {sorted(pred_groups)} | 群覆盖 {len(hit)}/{len(gold_groups)}")
        if unknown:
            print(f"     未映射到群: {unknown}")
print()
print(f"群级覆盖合计 {tot_h}/{tot_g} ({tot_h / tot_g * 100:.0f}%)")
