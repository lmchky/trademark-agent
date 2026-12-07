"""完整输入（f 后缀）版本的评测：只算置信度为强/中的类。"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]

CASES = ["C001", "C002", "C003", "C004", "C005", "C008", "C009"]
rows = []
for cid in CASES:
    case = json.loads(next((ROOT / "data/cases").glob(f"{cid}*/case.json")).read_text(encoding="utf-8"))
    gl = case.get("gold_labels", {})
    gold = set(gl.get("actual_classes") or []) | {int(k) for k in (gl.get("registered") or {})}
    lp = ROOT / f"data/runs/{cid}f.list.json"
    if not lp.exists():
        print(f"{cid} 缺 list")
        continue
    classes = json.loads(lp.read_text(encoding="utf-8"))["result"]["classes"]
    pred = {c["class_no"]: c for c in classes}
    main = {c["class_no"] for c in classes if c["confidence"] in ("强", "中")}
    rows.append({
        "cid": cid, "name": case["target_name"],
        "gold": sorted(gold), "main": sorted(main),
        "hit": sorted(gold & main), "miss": sorted(gold - main), "false": sorted(main - gold),
        "weak": sorted(set(pred) - main),
    })

print("| 案子 | 商标 | 金标类 | 主报类(强/中) | 命中 | 漏 | 误报 | 备选(弱) |")
print("|---|---|---|---|---|---|---|---|")
for r in rows:
    print(f"| {r['cid']} | {r['name']} | {r['gold']} | {r['main']} | "
          f"{len(r['hit'])}/{len(r['gold'])} | {r['miss'] or '-'} | {r['false'] or '-'} | {r['weak'] or '-'} |")

th = sum(len(r["hit"]) for r in rows)
tg = sum(len(r["gold"]) for r in rows)
tf = sum(len(r["false"]) for r in rows)
print(f"\n类命中 {th}/{tg}  误报 {tf} 个")
