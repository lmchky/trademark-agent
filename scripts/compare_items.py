"""选品层对照：agent 组装结果 vs 客户实际申报项。

只做统计，不改任何数据。
- 项召回：实际申报项在推荐结果里是否出现（按 name 完全相等，另记近似命中）
- 群召回：实际群号是否被推荐结果覆盖到
- 溢出：推荐里有多少项不在实际申报内（可能是合理扩展，也可能是噪音）
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ["C005", "C006", "C007", "C008", "C009"]
DIRS = {
    "C005": "C005-zhiju", "C006": "C006-benyinhu", "C007": "C007-yelua",
    "C008": "C008-jingce", "C009": "C009-jinxibizang",
}


def load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def main():
    tot_items = tot_hit = tot_grp = tot_grp_hit = tot_def = 0
    for cid in CASES:
        case = load_json(ROOT / "data" / "cases" / DIRS[cid] / "case.json")
        asm = load_json(ROOT / "data" / "runs" / f"{cid}.list.asm.json")

        # 推荐结果结构探测
        rec = {}
        body = asm.get("result", asm)
        classes = body.get("classes") or []
        for cl in classes:
            rec[cl.get("class_no") or cl.get("class")] = cl.get("items", [])

        print(f"\n=== {cid} {case['target_name']} ===")
        for f in case["filings"]:
            cn = f["class_no"]
            all_items = f["items"]
            actual = [i["name"] for i in all_items if not i.get("defensive")]
            defn = [i["name"] for i in all_items if i.get("defensive")]
            # 群口径同步剔除：只统计非防御项所落的群
            actual_g = {i.get("group_no") for i in all_items
                        if not i.get("defensive") and i.get("group_no")}
            got = rec.get(cn, [])
            got_names = [g.get("name") for g in got]
            got_g = {g.get("group_no") for g in got if g.get("group_no")}

            hit = [a for a in actual if a in got_names]
            miss = [a for a in actual if a not in got_names]
            extra = [g for g in got_names if g not in actual]
            gh = actual_g & got_g

            tot_items += len(actual); tot_hit += len(hit)
            tot_grp += len(actual_g); tot_grp_hit += len(gh)
            tot_def += len(defn)

            tip = f"（另 {len(defn)} 项防御占位不计）" if defn else ""
            print(f"  {cn} 类｜实际 {len(actual)} 项{tip}/{len(actual_g)} 群 → 推荐 {len(got)} 项/{len(got_g)} 群")
            print(f"    项召回 {len(hit)}/{len(actual)}｜群召回 {len(gh)}/{len(actual_g)}")
            if miss:
                print(f"    漏：{miss}")
            if extra:
                print(f"    溢({len(extra)})：{extra[:8]}{'…' if len(extra) > 8 else ''}")

    print(f"\n合计：项召回 {tot_hit}/{tot_items}（{tot_hit/tot_items:.0%}）"
          f"｜群召回 {tot_grp_hit}/{tot_grp}（{tot_grp_hit/tot_grp:.0%}）"
          f"｜已剔除防御占位 {tot_def} 项")


if __name__ == "__main__":
    sys.exit(main())
