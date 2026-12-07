"""按「选中群 × 最近似的在先商标」评估每类注册成功率（高 / 较高 / 中）。

口径：商标近似检索是按相似度降序返回的，审查员引证的在先商标基本落在前 10 件。
      所以只看前 10 件里，有多少件与本案实际要报的类似群重叠。
      重叠 0 件 → 高；1–2 件 → 较高；3 件以上（或只 1 件却覆盖八成以上目标群）→ 中。

不设「低」档：报就有机会，标「低」等于劝退。客户要知道的是
「撞得多、要预留分割或答辩方案」，不是「别报」。

同申请人的在先商标不算障碍，先剔除。

用法：
    python scripts/build_risk.py C009
    python scripts/build_risk.py --all
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from tm_agent import marks_ocr                        # noqa: E402
SEARCH = ROOT / "data" / "search"
RUNS = ROOT / "data" / "runs"
ASM = ROOT / "data" / "assemble"
ASM.mkdir(parents=True, exist_ok=True)

TOP_N = 10


def norm(s: str) -> str:
    return "".join((s or "").split()).replace("（", "(").replace("）", ")")


def _thumb_path(app_no: str) -> str | None:
    """检索阶段抓下来的商标缩略图（没有就返回 None，报告里留空）。"""
    p = ROOT / "data" / "thumb" / f"{app_no}.jpg"
    return str(p) if p.exists() else None


def _level(hit: int, cover: float) -> str:
    """按「前 10 件里撞了几件」分三档：高 / 较高 / 中。

    不设「低」——商标实务里报就有机会，标「低」等于劝退客户；
    撞得多只意味着要预留答辩、分割或换群方案。

    cover 只做参考记录，不参与分档：本案常常只报一两个群，
    一撞就满覆盖，拿它设阈值会把「较高」整档吃掉。
    """
    if hit >= 3:
        return "中"
    if hit >= 1:
        return "较高"
    return "高"


def build(cid: str, suffix: str = "") -> dict:
    case = json.loads(next((ROOT / "data/cases").glob(f"{cid}*/case.json"))
                      .read_text(encoding="utf-8"))
    sp = SEARCH / f"{cid}{suffix}.search.json"
    if not sp.exists():
        sp = SEARCH / f"{cid}.search.json"
    lp = RUNS / f"{cid}{suffix}.list.json"
    if not sp.exists():
        raise SystemExit(f"缺检索结果 {sp}")
    if not lp.exists():
        raise SystemExit(f"缺选品结果 {lp}")

    search = json.loads(sp.read_text(encoding="utf-8"))
    lst = json.loads(lp.read_text(encoding="utf-8"))["result"]
    me = norm((case.get("applicant") or {}).get("name", ""))

    by_class = {str(r["class_no"]): r for r in search["results"] if "error" not in r}
    classes = {}
    for c in lst["classes"]:
        cn = str(c["class_no"])
        my_groups = {i["group_no"] for i in c.get("items") or [] if i.get("group_no")}
        r = by_class.get(cn)
        if not r:
            classes[cn] = {"level": "待核", "hit": None, "note": "无检索数据"}
            continue

        third = [x for x in (r.get("records") or [])
                 if not (me and norm(x.get("applicant") or "") == me)]
        top = third[:TOP_N]
        mine = case.get("target_name") or ""
        hits = []
        for x in top:
            gs = set(x.get("groups") or [])
            ov = gs & my_groups
            if not ov:
                continue
            h = {"app_no": x["app_no"], "applicant": x.get("applicant"),
                 "date": x.get("date"), "overlap": sorted(ov),
                 "all_groups": sorted(gs),
                 "img": x.get("img"),
                 "thumb": _thumb_path(x["app_no"])}
            # 读图判名称：没图就留空，按「未知」计入，宁可保守
            if h.get("thumb"):
                txt, conf = marks_ocr.read(h["thumb"])
                verdict, sim = marks_ocr.compare(mine, txt)
                h["ocr"] = txt
                h["ocr_conf"] = round(conf, 2)
                h["name_verdict"] = verdict
                h["name_sim"] = sim
            hits.append(h)

        judged = [h for h in hits if h.get("name_verdict")]
        unknown = len(hits) - len(judged)
        near = sum(1 for h in judged if marks_ocr.is_near(h["name_verdict"]))
        eff = near + unknown                 # 没读到图的那几件，按「可能近似」保守计入

        covered = set()
        for h in hits:
            covered |= set(h["overlap"])
        cover = len(covered) / len(my_groups) if my_groups else 0.0
        level = _level(eff, cover)
        classes[cn] = {
            "level": level, "hit": len(hits), "near_hit": near, "unknown": unknown,
            "effective": eff,
            "cover": round(cover, 2),
            "top_n": len(top), "third_total": len(third),
            "my_groups": sorted(my_groups), "conflicts": hits,
        }

    rank = {"高": 0, "较高": 1, "中": 2}
    order = sorted(classes, key=lambda k: (rank.get(classes[k]["level"], 9),
                                           int(k)))
    out = {"case": cid, "name": case.get("target_name"), "self": me,
           "order": order, "classes": classes}
    (ASM / f"{cid}{suffix}-risk.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def main():
    args = sys.argv[1:]
    suffix = ""
    if args and args[0] == "--sfx":
        suffix, args = args[1], args[2:]
    if args and args[0] == "--all":
        ids = sorted(p.name.split("-")[0] for p in (ROOT / "data/cases").glob("C0*")
                     if p.is_dir())
        for cid in ids:
            try:
                d = build(cid, suffix)
            except SystemExit as e:
                print(f"{cid}: {e}")
                continue
            parts = [f"{k}@{v['level']}({v['hit']})" for k, v in d["classes"].items()]
            print(f"== {cid} {d['name']}  " + "  ".join(parts))
    else:
        d = build(args[0], suffix)
        print(json.dumps(d, ensure_ascii=False, indent=1)[:2500])


if __name__ == "__main__":
    main()
