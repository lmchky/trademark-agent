#!/usr/bin/env python
"""route 输出与案件实际申报的对照表。

评测口径（见 docs/route.md）分两层，这个脚本只算「类选对」这一层：
- 主类召回：实际申报过的类，是否都在 route 的 classes 里
- 硬错误：实际申报过的类，被 route 放进了 excluded
- 多报：route 报了、实际没报的类（可能是缺口，也可能是过度）
- 缺口：route 的 gaps 是否覆盖真实保护空白

「能否过」不在这里算——无引证商标数据，算了也是编的。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tm_agent.config import CASES_DIR, DATA_DIR  # noqa: E402


def load_case(case_id: str) -> dict:
    for d in sorted(CASES_DIR.glob(f"{case_id}-*")):
        return json.loads((d / "case.json").read_text(encoding="utf-8"))
    raise SystemExit(f"找不到案件 {case_id}")


def main() -> int:
    runs = DATA_DIR / "runs"
    route_files = sorted(p for p in runs.glob("C*.route*.json")
                         if not p.name.endswith(".list.json"))
    if not route_files:
        print("没有 route 结果可对照")
        return 1

    total_hit = total_miss = 0
    total_core_over = total_ms_miss = 0
    rows = []
    for f in route_files:
        route = json.loads(f.read_text(encoding="utf-8"))
        cid = route["case"]
        case = load_case(cid)
        actual = set(case.get("gold_labels", {}).get("actual_classes", []))
        pred = {c["class_no"] for c in route.get("classes", [])}
        excl = {c["class_no"] for c in route.get("excluded", [])}
        gaps = {g["class_no"] for g in route.get("gaps", [])}

        hit = actual & pred
        miss = actual - pred
        hard = actual & excl          # 把真实需要的类排除掉，最严重
        extra = pred - actual

        # v2：分层与最小集。核心类只该有一到两个，最小集是预算受限时的第一屏。
        tiers = {c["class_no"]: c.get("tier", "备选") for c in route.get("classes", [])}
        core = sorted(k for k, v in tiers.items() if v == "核心")
        ms = set((route.get("minimal_set") or {}).get("classes") or [])
        also = {a["class_no"] for a in (route.get("minimal_set") or {}).get("also_if") or []}
        # 覆盖率按「最小集 + 配套类」算：两个名额装不下的必选项，靠 also_if 补
        ms_miss = actual - (ms | also) if (ms or also) else set()

        total_hit += len(hit)
        total_miss += len(miss)
        total_core_over += max(0, len(core) - 2)
        total_ms_miss += len(ms_miss)
        src = "模型" if "llm" in f.name else "人工"
        rows.append((f"{cid}·{src}", case.get("target_name", ""), sorted(actual),
                     sorted(pred), sorted(miss), sorted(hard), sorted(extra), sorted(gaps),
                     core, sorted(ms), sorted(ms_miss), sorted(also)))

    w = 10
    print(f"{'案件':<{w}}{'商标':<8}{'实际':<14}{'推荐':<18}{'漏报':<10}{'硬错误':<10}{'多报':<12}缺口")
    print("-" * 100)
    for cid, name, actual, pred, miss, hard, extra, gaps, core, ms, ms_miss, also in rows:
        ms_s = "+".join(str(x) for x in ms) or "-"
        also_s = "+".join(str(x) for x in also) or "-"
        mm_s = str(ms_miss) if ms_miss else "-"
        print(f"{cid:<{w}}{name:<8}{str(actual):<14}{str(pred):<16}"
              f"{str(miss) or '-':<10}{str(hard) or '-':<10}{str(extra) or '-':<10}{gaps or '-'}")
        print(f"{'':<{w}}{'':<8}核心 {core or '-'} · 最小集 {ms_s} · 配套 {also_s} · 覆盖漏 {mm_s}")
    print("-" * 92)
    print(f"主类召回 {total_hit}/{total_hit + total_miss}")
    print(f"最小集+配套 覆盖漏报 {total_ms_miss} 个；核心类超过 2 个的情形 {total_core_over} 次")

    hard_errs = sum(1 for r in rows if r[5])
    if hard_errs:
        print(f"⚠ 有 {hard_errs} 个案件把真实需要的类放进了排除清单，属硬错误")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
