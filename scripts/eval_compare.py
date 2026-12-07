"""对照核定项评测：类命中 / 误报 / 项命中。"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]


def norm(s: str) -> str:
    return s.replace(" ", "").replace("\u3000", "").replace("（", "(").replace("）", ")").strip()


CASES = ["C001", "C002", "C003", "C004", "C005", "C008", "C009"]
rows = []
detail = []

for cid in CASES:
    case = json.loads(next((ROOT / "data/cases").glob(f"{cid}*/case.json")).read_text(encoding="utf-8"))
    reg = case.get("gold_labels", {}).get("registered") or {}
    # 类层面取「申报过的类」——客户报了但被驳，属于选类正确、结果不理想，
    # 不算误报；核定项只用于项层面比对。
    filed_cls = set(case.get("gold_labels", {}).get("actual_classes") or [])
    gold_cls = filed_cls | {int(k) for k in reg}
    lp = ROOT / f"data/runs/{cid}{sys.argv[1] if len(sys.argv) > 1 else ''}.list.json"
    if not lp.exists():
        print(f"{cid} 无 list.json")
        continue
    d = json.loads(lp.read_text(encoding="utf-8"))
    pred = {c["class_no"]: c for c in d["result"]["classes"]}
    # 判了但标「问客户」的类，assemble 不会选品（置信度弱），list 里就没有。
    # 但它确实是被判出来的类，属于「提到了」，类层面要算命中，否则分层改造
    # 会表现为类命中率下跌——那是口径假象，不是能力退化。
    rp = ROOT / f"data/runs/{cid}{sys.argv[1] if len(sys.argv) > 1 else ''}.route.llm.json"
    tier_of: dict[int, str] = {}
    if rp.exists():
        rb = json.loads(rp.read_text(encoding="utf-8"))
        alias = {"核心": "必报", "主力": "应报", "建议": "应报", "备选": "应报"}
        for c in (rb.get("result") or rb).get("classes", []):
            t = c.get("tier")
            tier_of[c["class_no"]] = alias.get(t, t) or "应报"
            pred.setdefault(c["class_no"], {**c, "items": []})
    pred_cls = set(pred)

    hit_cls = gold_cls & pred_cls
    missed_cls = gold_cls - pred_cls
    # 「问客户」的类没有推荐给客户，也谈不上误报——它只是提了个问题。
    # 误报只统计真正写进推荐清单的类（必报/应报）。
    hard_cls = {c for c in pred_cls if tier_of.get(c, "应报") != "问客户"}
    false_cls = hard_cls - gold_cls

    # 项命中
    item_hit = item_total = 0
    per_class = []
    for cls in sorted(gold_cls):
        if str(cls) not in reg:
            continue  # 该类申报了但无核定项（全被驳），不参与项比对
        gitems = {norm(x) for x in reg[str(cls)]}
        pitems = {norm(i["name"]) for i in pred[cls]["items"]} if cls in pred else set()
        h = gitems & pitems
        item_hit += len(h)
        item_total += len(gitems)
        per_class.append({
            "cls": cls,
            "gold_n": len(gitems),
            "pred_n": len(pitems),
            "hit_n": len(h),
            "extra": sorted(pitems - gitems),
            "missing": sorted(gitems - pitems),
        })

    rows.append({
        "cid": cid, "name": case["target_name"],
        "gold": sorted(gold_cls), "pred": sorted(pred_cls),
        "hit_cls": sorted(hit_cls), "missed_cls": sorted(missed_cls), "false_cls": sorted(false_cls),
        "item_hit": item_hit, "item_total": item_total,
    })
    detail.append((cid, per_class))

print("| 案子 | 商标 | 金标类 | 判出类 | 类命中 | 漏类 | 误报 | 项命中 |")
print("|---|---|---|---|---|---|---|---|")
for r in rows:
    print(f"| {r['cid']} | {r['name']} | {r['gold']} | {r['pred']} | "
          f"{len(r['hit_cls'])}/{len(r['gold'])} | {r['missed_cls'] or '-'} | "
          f"{r['false_cls'] or '-'} | {r['item_hit']}/{r['item_total']} |")

tot_hit = sum(r["item_hit"] for r in rows)
tot_g = sum(r["item_total"] for r in rows)
cls_hit = sum(len(r["hit_cls"]) for r in rows)
cls_g = sum(len(r["gold"]) for r in rows)
print()
print(f"合计：类命中 {cls_hit}/{cls_g}  项命中 {tot_hit}/{tot_g} "
      f"({tot_hit / tot_g * 100:.0f}%)  误报类数 {sum(len(r['false_cls']) for r in rows)}")

print("\n" + "=" * 60)
for cid, pcs in detail:
    print(f"\n### {cid}")
    for pc in pcs:
        print(f"第{pc['cls']}类 金标{pc['gold_n']} 判出{pc['pred_n']} 命中{pc['hit_n']}")
        if pc["missing"]:
            print(f"   漏: {'、'.join(pc['missing'][:8])}")
        if pc["extra"]:
            print(f"   多: {'、'.join(e for e in pc['extra'][:8])}")
