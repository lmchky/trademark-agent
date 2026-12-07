"""双要件筛查引擎。

输入一次近似检索的结果（在先前 8 名），输出风险分级与归因。

名字要件：新商标完整包含在先商标（或反之），且多余部分 ≤ 2 字（弱修饰）。
商品要件：目标群/项与在先商标的群/项是否有交集；缺明细时退化为群热度先验。

红线：任何一项数据缺失，结论必须标 unknown，不得替用户补判。
"""
from __future__ import annotations

import json
import os
import re
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEAK_MAX = 2

_PUNCT = re.compile(r"[\s·・．.、,，。:：;；\-—_/\\|()（）\[\]【】\"'“”‘’]")


def normalize(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = _PUNCT.sub("", s)
    return s.upper()


def containment(cand: str, mark: str, weak_max: int = WEAK_MAX):
    """返回 (hit, extra, why)。双向包含都算，但方向如实写明。"""
    c, m = normalize(cand), normalize(mark)
    if not m or len(m) < 2:
        return False, None, "在先商标过短（<2 字），不参与包含判定"
    if c == m:
        return False, None, "完全同名，视为本案自身"
    i = c.find(m)
    if i >= 0:
        extra = c[:i] + c[i + len(m):]
        if len(extra) <= weak_max:
            return True, extra, f"完整包含「{mark}」+ 附加「{extra or '无'}」"
        return False, extra, f"包含「{mark}」但附加「{extra}」超 {weak_max} 字"
    j = m.find(c)
    if j >= 0:
        extra = m[:j] + m[j + len(c):]
        if len(extra) <= weak_max:
            return True, extra, f"被在先商标「{mark}」完整包含 + 附加「{extra}」"
        return False, extra, f"被「{mark}」包含但附加「{extra}」超 {weak_max} 字"
    return False, None, "无包含关系"


def screen(cand: str, cls, marks, target_groups=None, target_items=None):
    """marks: [{name, groups?, items?, appno?, status?, owner?}]"""
    target_groups = [str(g) for g in (target_groups or [])]
    target_items = list(target_items or [])

    hits, passed = [], []
    for mk in marks:
        name = (mk.get("name") or "").strip()
        if not name:
            continue
        ok, extra, why = containment(cand, name)
        rec = {**mk, "hit": ok, "extra": extra, "why": why}
        (hits if ok else passed).append(rec)

    # ---- 商品要件（项级优先，群级退让；依据企权权 4505 同群一活一死）----
    product_level, product_detail = "unknown", []
    if hits:
        known = [h for h in hits if h.get("groups") or h.get("items")]
        if target_groups and known:
            collisions, same_group = [], []
            for h in known:
                g_hit = sorted(set(target_groups) & {str(g) for g in (h.get("groups") or [])})
                i_hit = sorted({normalize(x) for x in target_items}
                               & {normalize(x) for x in (h.get("items") or [])}) if target_items else []
                if i_hit:
                    collisions.append({"mark": h["name"], "groups": g_hit, "items": i_hit, "basis": "项级"})
                elif g_hit and target_items and h.get("items"):
                    same_group.append({"mark": h["name"], "groups": g_hit, "basis": "同群无同项"})
                elif g_hit:
                    collisions.append({"mark": h["name"], "groups": g_hit, "items": [],
                                       "basis": "群级（在先项明细缺失）"})
            if collisions:
                product_level, product_detail = "hit", collisions
            elif same_group:
                product_level, product_detail = "same-group", same_group
            else:
                product_level, product_detail = "miss", ["名字命中的在先商标与目标群/项均无交集"]
        else:
            product_detail = ["在先商标缺群/项明细，商品要件无法判定，需按群回查"]

    # ---- 合并 ----
    name_hit = bool(hits)
    if name_hit and product_level == "hit":
        overall, headline = "red", "名字与商品双要件同时成立，按现有口径应驳回"
    elif name_hit and product_level == "same-group":
        overall, headline = "yellow-group", "名字成立，且与在先商标同群但不同项——按企权权实证可过，仍需逐项核"
    elif name_hit and product_level == "unknown":
        overall, headline = "yellow-name", "名字要件成立；商品要件缺数据，必须回查该群在先项后再定"
    elif name_hit and product_level == "miss":
        overall, headline = "green-name", "名字撞了但商品不撞，按现口径可通过（名字仍有争议空间）"
    elif not name_hit and product_level == "hit":
        overall, headline = "yellow-product", "名字未判近似，纯商品要件冲突，换群或砍项可解"
    elif not name_hit and product_level == "unknown":
        overall, headline = "unknown", "名字未命中；商品要件未核，需单独查该类在先项"
    else:
        overall, headline = "green", "两个要件均未触发"

    actions = []
    if overall == "red":
        actions = ["换到无冲突的类似群", "或砍掉冲突项，只保留干净项", "改名可解，但成本高于换群"]
    elif overall == "yellow-group":
        actions = ["逐项比对该群在先项，只保留与在先项不重合的具体商品", "不要整群替换，同群仍可能一活一死"]
    elif overall == "yellow-name":
        actions = ["先按群回查在先项，确认商品要件", "若商品不撞则可提，准备显著性/整体性论证"]
    elif overall == "yellow-product":
        actions = ["优先换到业务上讲得通、在先商标更少的群", "无法换群则砍掉冲突项"]
    elif overall == "green-name":
        actions = ["可直接报；被驳时以商品不类似抗辩"]

    return {
        "cand": cand,
        "cls": cls,
        "weak_max": WEAK_MAX,
        "name_hit": name_hit,
        "hits": hits,
        "passed": passed,
        "product_level": product_level,
        "product_detail": product_detail,
        "overall": overall,
        "headline": headline,
        "actions": actions,
        "data_completeness": {
            "marks_with_groups": sum(1 for h in hits if h.get("groups")),
            "marks_total": len(hits),
            "target_items": len(target_items),
        },
    }


def render(res) -> str:
    L = []
    L.append(f"【{res['cand']}】第 {res['cls']} 类 —— {res['overall']}")
    L.append(res["headline"])
    L.append("")
    if res["hits"]:
        L.append("名字要件命中：")
        for h in res["hits"]:
            tail = f"  申请号 {h['appno']}" if h.get("appno") else ""
            L.append(f"  · {h['name']} —— {h['why']}{tail}")
    else:
        L.append("名字要件：未命中（" + "；".join(f"{p['name']}:{p['why']}" for p in res["passed"][:6]) + "）")
    L.append("")
    L.append(f"商品要件：{res['product_level']}")
    for d in res["product_detail"][:6]:
        if isinstance(d, str):
            L.append(f"  · {d}")
        else:
            parts = [f"在先「{d['mark']}」"]
            if d.get("groups"):
                parts.append("群 " + "/".join(d["groups"]))
            if d.get("items"):
                parts.append("项 " + "、".join(d["items"]))
            if d.get("basis"):
                parts.append(d["basis"])
            L.append("  · " + "，".join(parts))
    L.append("")
    if res["actions"]:
        L.append("建议动作：")
        for a in res["actions"]:
            L.append(f"  - {a}")
    return "\n".join(L)


if __name__ == "__main__":
    import sys
    payload = json.load(sys.stdin)
    print(render(screen(**payload)))
