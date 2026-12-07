#!/usr/bin/env python
"""TM-Agent CLI。

用法：
    python scripts/tm.py init-db
    python scripts/tm.py load-index
    python scripts/tm.py stats
    python scripts/tm.py import-class --class 35 --json data/catalog/class35.json
    python scripts/tm.py groups --class 35
    python scripts/tm.py items --class 35 --group 3501
    python scripts/tm.py check --code 350111
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tm_agent import assemble as assemble_mod  # noqa: E402
from tm_agent import catalog, db, intake, llm, report, router  # noqa: E402
from tm_agent import screen as screen_mod  # noqa: E402
from tm_agent.config import CATALOG_DIR, DATA_DIR, ensure_dirs  # noqa: E402


def cmd_init_db(_args) -> int:
    ensure_dirs()
    conn = db.init_db()
    conn.close()
    print(f"数据库已初始化：{db.DB_PATH}")
    return 0


def cmd_load_index(_args) -> int:
    conn = db.connect()
    n = catalog.load_class_index(conn)
    conn.close()
    print(f"已导入 {n} 个大类起始页索引")
    return 0


def cmd_stats(_args) -> int:
    conn = db.connect()
    s = catalog.stats(conn)
    conn.close()
    print(f"版本      : {s['edition']}")
    print(f"大类      : {s['classes']}")
    print(f"群组      : {s['groups']}")
    print(f"服务项    : {s['items']}")
    print(f"已有条目的类: {s['classes_with_items']}")
    return 0


def cmd_import_class(args) -> int:
    path = Path(args.json) if args.json else CATALOG_DIR / f"class{args.cls}.json"
    if not path.exists():
        print(f"找不到数据文件：{path}")
        return 1
    data = json.loads(path.read_text(encoding="utf-8"))
    conn = db.connect()

    # 整类重建语义：先清掉该类旧行，避免历史解析残留堆积
    conn.execute("DELETE FROM catalog_item  WHERE class_no=?", (args.cls,))
    conn.execute("DELETE FROM catalog_group WHERE class_no=?", (args.cls,))
    conn.commit()

    groups = data.get("groups", [])
    if groups:
        n_g = catalog.upsert_groups(conn, groups, class_no=args.cls)
        print(f"群组写入 {n_g} 条")

    items = data.get("items", [])
    if items:
        n_i = catalog.upsert_items(conn, items)
        print(f"服务项写入 {n_i} 条")

    conn.close()
    print(f"完成：第 {args.cls} 类")
    return 0


def cmd_groups(args) -> int:
    conn = db.connect()
    rows = catalog.get_groups(conn, args.cls)
    conn.close()
    if not rows:
        print(f"第 {args.cls} 类暂无群组数据")
        return 0
    for r in rows:
        flag = "" if r["is_valid"] else "  [无效类似群]"
        print(f"{r['group_no']}  {r['group_name'] or ''}{flag}")
    return 0


def cmd_items(args) -> int:
    conn = db.connect()
    rows = catalog.get_items(conn, args.cls, args.group)
    conn.close()
    if not rows:
        print(f"{args.cls} 类 {args.group} 群组暂无条目")
        return 0
    for r in rows:
        print(f"{r['code']}  {r['name']}  {r['tags'] or ''}".rstrip())
    print(f"--- 共 {len(rows)} 条 ---")
    return 0


def cmd_check(args) -> int:
    conn = db.connect()
    rows = catalog.check_item(conn, args.code)
    conn.close()
    if not rows:
        print(f"{args.code} 不在库中 —— 视为幻觉，禁止使用")
        return 1
    for row in rows:
        print(f"{row['code']}  {row['name']}  "
              f"({row['class_no']} 类 / {row['group_no']} 群组, {row['edition']})")
    return 0


def cmd_search(args) -> int:
    conn = db.connect()
    rows = catalog.search_name(conn, args.q, class_no=args.cls, limit=args.limit)
    conn.close()
    if not rows:
        print(f'没有匹配「{args.q}」的项目')
        return 0
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    for r in rows:
        tag = r["code"] or "（无编码）"
        five = "五方" if r["five_party"] else "非五方"
        kind = "标准" if r["kind"] == "standard" else "表外"
        print(f'{tag:<9}{r["class_no"]:>3}类/{r["group_no"]:<6}{r["name"]}  '
              f'[{kind}·{five}]')
    print(f'--- 共 {len(rows)} 条 ---')
    return 0


def cmd_validate(args) -> int:
    names = [n for n in args.names.split("|") if n.strip()]
    conn = db.connect()
    rows = catalog.validate_names(conn, names, class_no=args.cls)
    conn.close()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0

    for r in rows:
        if r["verdict"] == "standard":
            print(f'  ✅ {r["code"]}  {r["name"]}  '
                  f'[{"/".join(map(str, r["classes"]))}类·{",".join(r["groups"])}]')
        elif r["verdict"] == "extra":
            print(f'  ✅ （无编码） {r["name"]}  '
                  f'[{"/".join(map(str, r["classes"]))}类·{",".join(r["groups"])}]  '
                  f'表外可接受')
        else:
            s = "；建议：" + "、".join(r["suggestions"]) if r["suggestions"] else ""
            print(f'  ❌ {r["input"]}  库中不存在{s}')

    ok = sum(1 for r in rows if r["verdict"] != "unknown")
    print(f"--- {ok}/{len(rows)} 项可申报 ---")
    return 0 if ok == len(rows) else 1


def cmd_profile(args) -> int:
    text = args.text
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    profile = intake.build_profile(text)

    if args.save:
        out = DATA_DIR / "runs" / f"{args.save}.profile.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(profile, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"已保存 {out}")

    if args.json:
        print(json.dumps(profile, ensure_ascii=False, indent=2))
    else:
        print(intake.render(profile))
    return 0


def cmd_context(args) -> int:
    conn = db.connect()
    classes = [int(x) for x in args.classes.split(",")] if args.classes else None
    text = catalog.build_route_context(conn, classes, args.samples)
    conn.close()
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"已写入 {out}（{len(text)} 字）")
    else:
        print(text)
    return 0


def cmd_pack(args) -> int:
    """把一个案件拼成 route 层要吃的提示包。

    默认不写入 gold label（实际申报类别），防止模型偷看答案——
    这是评测里最容易犯的作弊，必须由工具层强制，不能靠自觉。
    """
    case_dir = Path(args.case)
    if not case_dir.exists():
        cands = sorted(DATA_DIR.glob(f"cases/{args.case}*"))
        if not cands:
            print(f"找不到案件 {args.case}")
            return 1
        case_dir = cands[0]

    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    brief_p = case_dir / "brief.txt"
    brief = brief_p.read_text(encoding="utf-8").strip() if brief_p.exists() else ""

    profile = intake.build_profile(brief) if brief else {"raw": "", "notes": []}

    conn = db.connect()
    ctx_l1 = catalog.build_route_context(conn, None, 0)
    ctx_l2 = catalog.build_route_context(
        conn, [int(x) for x in args.classes.split(",")], args.samples) if args.classes else ""
    conn.close()

    lines = [
        f"# route 提示包 · {case.get('case_id')} {case.get('target_name')}",
        "",
        "## 协议",
        "严格按 `docs/route.md` 的输入/输出/硬规则执行。不确定的进 questions，不许默认。",
        "",
        "## 客户原话（不可改写）",
        brief or "（缺 brief.txt，需补）",
        "",
        "## intake 画像",
        "```json",
        json.dumps(profile, ensure_ascii=False, indent=2),
        "```",
        "",
    ]
    if args.with_gold:
        lines += [
            "## ⚠ 实际申报（调试用，正式评测禁止包含）",
            json.dumps(case.get("gold_labels", {}), ensure_ascii=False, indent=2),
            "",
        ]
    lines += [
        "## 已知角色信息" if case.get("role") else "",
    ]
    if case.get("role"):
        lines += [f"- 角色：{case['role']}（依据：{case.get('role_evidence', '')}）", ""]
    lines += [
        "## 类别上下文 L1（全 45 类，群组级）",
        ctx_l1,
        "",
    ]
    if ctx_l2:
        lines += ["## 类别上下文 L2（候选类，附代表项目）", ctx_l2, ""]
    lines += [
        "## 输出要求",
        f"写入 `data/runs/{case.get('case_id')}.route.json`，字段见协议。",
    ]

    text = "\n".join(x for x in lines)
    out = DATA_DIR / "runs" / f"{case.get('case_id')}.prompt.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"提示包已写入 {out}（{len(text)} 字）")
    if args.with_gold:
        print("⚠ 已包含实际申报答案，只可用于调试，不得用于评测")
    return 0


def cmd_assemble(args) -> int:
    route_p = Path(args.route)
    if not route_p.exists():
        cands = sorted((DATA_DIR / "runs").glob(f"{args.route}*.route*.json"),
                       key=lambda p: (0 if ".llm." in p.name else 1, p.name))
        if not cands:
            print(f"找不到 route 结果 {args.route}")
            return 1
        route_p = cands[0]
    route = json.loads(route_p.read_text(encoding="utf-8"))

    conn = db.connect()
    avoid = assemble_mod._load_avoid(args.avoid) if args.avoid else {}
    result = assemble_mod.assemble(conn, route, per_class=args.per_class,
                                  include_weak=args.include_weak, avoid=avoid)
    check = assemble_mod.verify(conn, result)
    conn.close()

    out = DATA_DIR / "runs" / f"{route.get('case')}.list.json"
    out.write_text(json.dumps({"result": result, "verify": check},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps({"result": result, "verify": check},
                         ensure_ascii=False, indent=2))
    else:
        print(assemble_mod.render(result, check))
        print(f"\n已写入 {out}")
    return 0 if check["ok"] else 1


def cmd_route_llm(args) -> int:
    """让模型做类别判断，本地只做事实校验。"""
    case_dir = Path(args.case)
    if not case_dir.exists():
        cands = sorted(DATA_DIR.glob(f"cases/{args.case}*"))
        if not cands:
            print(f"找不到案件 {args.case}")
            return 1
        case_dir = cands[0]

    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    brief_p = Path(args.brief) if getattr(args, "brief", None) else case_dir / "brief.txt"
    if not brief_p.exists():
        print(f"{case_dir} 缺 brief.txt，无法判断")
        return 1
    brief = brief_p.read_text(encoding="utf-8").strip()
    profile = intake.build_profile(brief)

    conn = db.connect()
    ctx = catalog.build_route_context(conn, None, 0)

    known_role = case.get("role") if args.use_role else None
    messages = router.build_messages(profile, ctx, known_role)
    problems: list[str] = []

    try:
        runs = []
        for i in range(max(1, args.samples)):
            raw = llm.chat_json(messages, temperature=args.temperature,
                                max_tokens=args.max_tokens)
            clean_i, prob_i = router.sanitize(conn, raw, brief)
            runs.append(clean_i)
            if prob_i:
                problems.extend(f"第{i+1}次：{p}" for p in prob_i)
            if args.samples > 1:
                print(f"  采样 {i+1}/{args.samples}：类别 {[c['class_no'] for c in clean_i['classes']]}")
    except Exception as e:            # noqa: BLE001 - 单点失败要报清楚
        print(f"调用失败：{e}")
        conn.close()
        return 1

    conn.close()
    clean = router.vote(runs) if len(runs) > 1 else runs[0]

    clean["case"] = getattr(args, "out", None) or case.get("case_id")
    clean["target_name"] = case.get("target_name")
    clean["engine"] = f"llm:{llm.config()['model']}"
    clean["protocol"] = "docs/route.md v1"
    clean["sanitize_problems"] = problems

    out = DATA_DIR / "runs" / f"{getattr(args, 'out', None) or case.get('case_id')}.route.llm.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(clean, ensure_ascii=False, indent=2))
    else:
        print(f"# {case.get('case_id')} {case.get('target_name')} · {clean['role']}")
        ms = clean.get("minimal_set") or {}
        if ms.get("classes"):
            print(f"\n只报一两类的话：{'+'.join(str(x) for x in ms['classes'])} 类")
            if ms.get("reason"):
                print(f"   {ms['reason']}")
        for a in ms.get("also_if") or []:
            print(f"   还要加：{a['class_no']} 类 —— {a['when']}")
        for c in clean["classes"]:
            gs = "，".join(f"{g['group_no']} {g['why']}" for g in c["groups"])
            votes = f" · {c['votes']}" if c.get("votes") else ""
            print(f"\n[{c.get('tier', '备选')}] {c['class_no']} 类"
                  f"（{c['confidence']}{votes}）{c['reason']}")
            print(f"   群组：{gs}")
            print(f"   关键词：{'、'.join(c['focus'])}")
        print("\n排除：")
        for e in clean["excluded"]:
            print(f"   {e['class_no']} 类 — {e['reason']}")
        print("\n缺口：")
        for g in clean["gaps"]:
            print(f"   {g['class_no']} 类 · {g['action']} → {g['item']}")
        if clean.get("assumptions"):
            print("\n假设（哪条不对直接说）：")
            for a in clean["assumptions"]:
                print(f"   · {a['assumption']}")
                if a.get("if_wrong"):
                    print(f"     若不成立：{a['if_wrong']}")
        if problems:
            print("\n本地校验剔除：")
            for p in problems:
                print(f"   · {p}")
        print(f"\n已写入 {out}")
    return 0


def cmd_screen(args) -> int:
    """单类近似筛查：吃检索结果，出红黄绿。"""
    if args.input:
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    else:
        payload = json.load(sys.stdin)
    res = screen_mod.screen(**payload)

    if args.save:
        out = DATA_DIR / "screens" / f"{args.save}-{res['cls']}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已保存 {out}", file=sys.stderr)

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(screen_mod.render(res))
    return 0


def _load_route(arg: str) -> dict:
    p = Path(arg)
    if not p.exists():
        cands = sorted((DATA_DIR / "runs").glob(f"{arg}*.route*.json"),
                       key=lambda p: (0 if ".llm." in p.name else 1, p.name))
        if not cands:
            raise SystemExit(f"找不到 route 结果 {arg}")
        p = cands[0]
    return json.loads(p.read_text(encoding="utf-8"))


def _load_list(route: dict, arg: str | None) -> dict:
    if arg:
        p = Path(arg)
        if not p.exists():
            p = DATA_DIR / "runs" / f"{arg}.list.json"
    else:
        p = DATA_DIR / "runs" / f"{route.get('case')}.list.json"
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    return data.get("result", data)


def _load_screens(case: str) -> dict:
    out = {}
    d = DATA_DIR / "screens"
    if not d.exists():
        return out
    for p in d.glob(f"{case}-*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            out[str(data["cls"])] = data
        except Exception:  # noqa: BLE001 - 单个坏文件不该拖垮报告
            continue
    return out


def cmd_plan(args) -> int:
    route = _load_route(args.route)
    cand = args.name or route.get("target_name") or route.get("case")
    plan = report.build_plan(cand, route, data_date=args.data_date)
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print(report.render_plan(plan))
    return 0


def cmd_namecheck(args) -> int:
    from tm_agent import namecheck
    brief = ""
    if args.brief:
        brief = Path(args.brief).read_text(encoding="utf-8")
    r = namecheck.check(args.name, brief, is_agency=args.agency)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    tag = {"block": "不能报", "warn": "需确认", "pass": "规则层通过"}[r["verdict"]]
    print(f"【{tag}】{args.name}")
    print(r["summary"])
    for f in r["findings"]:
        print(f"  - [{f['level']}] {f['rule']} {f['law']} 命中「{f['hit']}」")
        print(f"      {f['msg']}")
    if args.out:
        md = report.build_name_block(args.name, r, brief)
        (ROOT / "data" / "runs" / f"{args.out}.名称意见.md").write_text(
            md, encoding="utf-8")
        print("已写入 名称意见.md")
    return 1 if r["verdict"] == "block" else 0


def cmd_report(args) -> int:
    route = _load_route(args.route)
    case = route.get("case") or "case"
    cand = args.name or route.get("target_name") or case
    lists = _load_list(route, args.list)
    screens = _load_screens(args.screen_case or case)

    if args.brief:
        brief = Path(args.brief).read_text(encoding="utf-8")
    else:
        brief_p = DATA_DIR / "cases" / case / "brief.txt"
        if not brief_p.exists():
            # 完整输入版（后缀 f）的 brief 放在 _full 下，按去掉后缀的 id 取
            alt = DATA_DIR / "cases" / "_full" / f"{str(case).rstrip('f')}.brief.txt"
            if alt.exists():
                brief_p = alt
        if not brief_p.exists():
            cands = sorted((DATA_DIR / "cases").glob(f"{case}*"))
            if cands and (cands[0] / "brief.txt").exists():
                brief_p = cands[0] / "brief.txt"
        brief = brief_p.read_text(encoding="utf-8") if brief_p.exists() else ""

    rp = DATA_DIR / "assemble" / f"{case}-risk.json"
    if not rp.exists():
        # f 后缀是完整输入版，风险清单按同一后缀单独生成
        rp = DATA_DIR / "assemble" / f"{str(case).rstrip('f')}-risk.json"
    risks = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else None

    text = report.build(cand, brief, route, lists, screens, meta={
        "today": date.today().isoformat(),
        "data_date": args.data_date,
        "minimal_set": route.get("minimal_set"),
    }, risks=risks)
    out = DATA_DIR / "runs" / f"{case}.报告.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n已写入 {out}", file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="tm")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init-db").set_defaults(func=cmd_init_db)
    sub.add_parser("load-index").set_defaults(func=cmd_load_index)
    sub.add_parser("stats").set_defaults(func=cmd_stats)

    p = sub.add_parser("import-class")
    p.add_argument("--class", dest="cls", type=int, required=True)
    p.add_argument("--json", default=None)
    p.set_defaults(func=cmd_import_class)

    p = sub.add_parser("groups")
    p.add_argument("--class", dest="cls", type=int, required=True)
    p.set_defaults(func=cmd_groups)

    p = sub.add_parser("items")
    p.add_argument("--class", dest="cls", type=int, required=True)
    p.add_argument("--group", required=True)
    p.set_defaults(func=cmd_items)

    p = sub.add_parser("check")
    p.add_argument("--code", required=True)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("search")
    p.add_argument("--q", required=True)
    p.add_argument("--class", dest="cls", type=int, default=None)
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("validate")
    p.add_argument("--names", required=True, help="用 | 分隔的多个项目名称")
    p.add_argument("--class", dest="cls", type=int, default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("profile", help="把客户原话整理成业务画像（intake 层）")
    p.add_argument("--text", default=None)
    p.add_argument("--file", default=None, help="从 txt 文件读入原话")
    p.add_argument("--save", default=None, help="另存为 data/runs/<名>.profile.json")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("context", help="拼出 route 层要吃的类别上下文")
    p.add_argument("--classes", default=None, help="逗号分隔；给了就对这些类附样本项")
    p.add_argument("--samples", type=int, default=3, help="每组样本项条数")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_context)

    p = sub.add_parser("pack", help="把案件拼成 route 提示包（默认不含答案）")
    p.add_argument("--case", required=True, help="案件目录名或编号，如 C001 或 C001-quanxingdun")
    p.add_argument("--classes", default=None, help="候选类，逗号分隔，用于附 L2 上下文")
    p.add_argument("--samples", type=int, default=3)
    p.add_argument("--with-gold", action="store_true", help="调试用：把实际申报写入提示包")
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("assemble", help="route 结果 → 具体项目清单")
    p.add_argument("--route", required=True, help="route 结果文件名或案件号")
    p.add_argument("--per-class", type=int, default=10)
    p.add_argument("--include-weak", action="store_true", help="把弱置信类别也展开")
    p.add_argument("--avoid", help="回避清单 JSON 路径（在先商标已核定的项/群）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_assemble)

    p = sub.add_parser("route-llm", help="让模型做类别判断（本地只做事实校验）")
    p.add_argument("--case", required=True)
    p.add_argument("--temperature", type=float, default=0.2)
    p.add_argument("--max-tokens", type=int, default=6000)
    p.add_argument("--samples", type=int, default=3,
                   help="采样次数；>1 时按过半投票聚合（应对模型波动）。默认 3 次")
    p.add_argument("--use-role", action="store_true",
                   help="把案件档案里的角色作为已知条件传入（会降低难度）")
    p.add_argument("--brief", help="用指定文件替代 case 目录里的 brief.txt")
    p.add_argument("--out", help="结果文件名前缀，默认用案件号（用于区分不同输入）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_route_llm)

    p = sub.add_parser("screen", help="单类近似筛查：检索结果 → 红黄绿")
    p.add_argument("--input", default=None, help="JSON 文件；不给则从 stdin 读")
    p.add_argument("--save", default=None,
                   help="存为 data/screens/<名>-<类>.json，建议传案件号")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_screen)

    p = sub.add_parser("namecheck", help="商标名合规筛查（禁用标志/显著性/代理机构）")
    p.add_argument("name")
    p.add_argument("--brief", default=None)
    p.add_argument("--agency", action="store_true", help="申请人是商标代理机构")
    p.add_argument("--out", default=None, help="同时写一份名称意见到 data/runs/<out>.名称意见.md")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_namecheck)

    p = sub.add_parser("plan", help="生成检索工单：该查哪些类、输入什么检索要素")
    p.add_argument("--route", required=True)
    p.add_argument("--name", default=None, help="商标名；缺省取 route 里的 target_name")
    p.add_argument("--data-date", default="未知")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("report", help="合成给客户的注册建议书")
    p.add_argument("--route", required=True)
    p.add_argument("--list", default=None, help="assemble 结果；缺省按案件号找")
    p.add_argument("--screen-case", default=None, help="screens 文件前缀，缺省同案件号")
    p.add_argument("--brief", default=None)
    p.add_argument("--name", default=None)
    p.add_argument("--data-date", default="未知")
    p.set_defaults(func=cmd_report)

    args = ap.parse_args()
    if args.cmd == "profile" and not (args.text or args.file):
        ap.error("profile 需要 --text 或 --file")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())


