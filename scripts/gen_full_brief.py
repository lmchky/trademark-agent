"""把 brief.txt 与 case.json 的业务动作合并成「完整输入」，用于测能力上限。"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/cases/_full"
OUT.mkdir(parents=True, exist_ok=True)

for p in sorted((ROOT / "data/cases").glob("C0*/case.json")):
    case = json.loads(p.read_text(encoding="utf-8"))
    cid = case["case_id"]
    brief_p = p.parent / "brief.txt"
    brief = brief_p.read_text(encoding="utf-8").strip() if brief_p.exists() else ""
    acts = case.get("business_actions") or []
    parts = [f"客户描述：{brief}", ""]
    if acts:
        parts.append("客户还说明了这些具体业务动作：")
        parts += [f"- {a}" for a in acts]
    text = "\n".join(parts)
    (OUT / f"{cid}.brief.txt").write_text(text, encoding="utf-8")
    print(f"{cid} → {len(text)} 字，业务动作 {len(acts)} 条")
