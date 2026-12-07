"""route 引擎：把判断交给模型，把校验留在本地。

三条产品约定（用户 2026-12-06 定，改前先读）：
1. **输出是强参考，不是决定**。客户会按预算从里面挑 1–2 类，
   所以必须给优先级（核心/建议/备选），而不是一锅端。
   多报不心疼——心疼的是「没告诉他哪个最重要」。
2. **不向用户提问**。不确定的地方一律转成「显式假设 + 假设不成立会怎样」，
   直接往下走。人要能一眼看到「你不确定的是哪件事」，而不是被追问打断。
3. **必须给最小可行动集**：如果只报 1–2 类，报哪几类。这是预算受限时最有用的那一句话。

分工：模型负责判断，程序负责事实（群组号是否存在、类号是否越界）。
"""

from __future__ import annotations

import json
import re

from . import catalog

CONFIDENCE = ("强", "中", "弱")
# 分层标准是「不报会怎样」，不是「重不重要」。
# 旧值（核心/建议/备选）保留映射，老 route 文件不用重跑也能正常出报告。
TIERS = ("必报", "应报", "问客户", "防御")
TIER_ALIAS = {"核心": "必报", "建议": "应报", "主力": "应报", "备选": "应报"}
MINIMAL_MAX = 2          # 「只报一两类」的实务上限

# 描述「向外获取」而非「本方经营」的动词：命中则证据可疑
NON_BUSINESS = ("学习", "参考", "借鉴", "对标", "了解", "考察", "听说", "模仿", "参观")
_NORM_RE = re.compile(r"[\s，。、；：""''（）()\[\]【】!？?,.;:——\-]+")


def _norm(s: str) -> str:
    return _NORM_RE.sub("", s or "")


def check_evidence(quote: str, brief: str) -> tuple[str, str]:
    """校验类目证据。返回 (level, why)，level 为 ok / soft / hard。

    hard：证据缺失或不在原话里 → 该类无依据，必须剔除。
    soft：证据含「学习/参考」类动词 → 可能是在说向外获取，降级但不删。
    """
    q = _norm(quote)
    if len(q) < 6:
        return "hard", "没给证据或不足 6 字"
    if q not in _norm(brief):
        return "hard", "证据不是客户原话里的片段"
    for w in NON_BUSINESS:
        if w in quote:
            return "soft", f"证据含「{w}」，像是在说从别人那里获取"
    return "ok", ""


def _rescue_evidence(focus: list[str], brief: str) -> str:
    """模型引错原句时，用该类的业务核心词回原文捞一句。

    brief 只有一两句话时，模型很容易把不同句子拼在一起当证据，
    结果被闸门整类剔除——类判对了，证据引错了。
    这里只做「原句里确实有这个词」的救援，不放松闸门本身。
    """
    import re

    segs = [s.strip() for s in re.split(r"[，。；、,.;\n]", brief) if s.strip()]
    for f in focus:
        f = str(f).strip()
        if len(_norm(f)) < 2:
            continue
        for s in segs:
            if f in s and len(_norm(s)) >= 6:
                return s
    return ""

PROTOCOL = """你是中国大陆商标注册的类别规划专家。客户拿到的是一份「强参考」，
他会按预算从里面挑 1–2 个类别去申报。所以你的输出必须回答一件事：
**哪一个（或两个）类别是必须的，其余的为什么只是建议。**

判断前在内部回答四个问题（不要输出过程）：
1. 客户角色：著作权人/权利人、代理分销、平台撮合、服务提供者
2. 商标出现在哪：官网、App、门店、包装、直播间、被授权方商品
3. 谁在用：自己用、被授权方用、客户用
4. 卖的是什么：成品（商品）、服务、交易场所

硬规则（违反即错）：
- 「自用 / 权利行使」不产生类别；「为他人提供」才需要注册。
- **主体过滤（最容易犯的错）**：原话里「在 X 学习 / 参考 X / 借鉴 X / 对标 X / 了解 X」这类句子，
  描述的是客户**向外获取**，X 不是本案业务，不得据此判类。
  例：「在知巨学习文化类运营」→ 不得推出 41 类培训；「参考某平台做法」→ 不得推出 42 类平台服务。
  同理，「客户是谁、我们从谁那里学」都不构成我方的服务事实。
- **每个类必须有原话证据**：`classes[].evidence` 必须是从客户原话中**原样复制**的连续片段（≥6 字），
  且该片段说的是**本方在做什么**（我方卖什么、提供什么、经营什么），
  不能是「客户去买什么」「我们向谁学习」「同行怎么做」。
  找不到这样的证据，这个类就不该出现在 classes 里——宁可少给，不许编。
- 「卖成品」≠「提供服务」：卖做好的设计素材不落 42 类设计服务。
- 载体不等于服务：网站/小程序/App 自用不产生 42 类；替客户建、替客户运营才是。
  反过来，靠平台向用户提供工具或服务，平台本身就是 42 类服务，不是「自用载体」。
- 入驻第三方平台（抖音、淘宝）不等于从事该平台类服务。
- **形态类从严。** 只有当原话显示客户**已经在用**该形态承载业务时，才写进 classes：
  已上线 App/小程序商城 → 9 类；用自有网站对外招商或宣传推广 → 35 类。
  写进去时用「建议」层，evidence 里给出对应原句（如「已有小程序商城」）。
  凡是「可能做 / 计划做 / 若以…形式」的，一律写进 assumptions，**不进 classes**。
  这条会砍掉大部分 9 类和 42 类，这是对的：形态没落地就先报，等于猜。
  反例要防：**自有域名不等于 45 类**——只有对外提供域名注册/租赁/管理服务才落 450233，
  单纯保护自己的域名属防御性占位，不进推荐。
- 群组要具体：只给类不给群，等于没判断。
- 缺口要保守：没有业务事实支撑的类别不要写进 gaps。

**禁止向客户提问。** 凡是不确定的事实，写进 assumptions：
说明你按什么假设推进、依据是什么、这个假设若不成立会多出或少掉哪些类别。
客户看完可以直接说「这条假设不对」，比你问他三个问题更省事。

只输出一个 JSON 对象，不要解释、不要 Markdown 围栏。结构：
{
  "role": "角色（中文短语）",
  "answers": {"商标出现在哪": "...", "谁在用": "...", "卖的是什么": "..."},
  "minimal_set": {"classes": [35, 42], "reason": "预算只够一到两类时的选择与理由",
                  "also_if": [{"class_no": 9, "when": "工具若以 App/客户端交付则须追加"}]},
  "classes": [
    {"class_no": 35, "tier": "必报|应报|问客户|防御", "confidence": "强|中|弱",
     "evidence": "从客户原话原样复制的连续片段，≥6 字，主语必须是本方",
     "reason": "为什么是这个类，指向业务事实；tier=必报 时必须写清「不报的后果」",
     "focus": ["该类的业务核心词，3-8 个，用于后续挑选项目"],
     "groups": [{"group_no": "3503", "why": "为什么覆盖这个群"}]}
  ],
  "questions": [{"class_no": 41, "ask": "电商教学是对外收费开课，还是只随货赠送？"}],
  "excluded": [{"class_no": 42, "reason": "为什么排除，要具体到业务事实"}],
  "gaps": [{"class_no": 9, "action": "业务动作", "item": "库中项目名", "why": "为什么是空白"}],
  "assumptions": [
    {"assumption": "按「自有 IP、非代客许可」处理", "basis": "文案只提授权，未提代理第三方",
     "if_wrong": "若为代理第三方 IP，需增 45 类 4506 知识产权许可"}
  ]
}
分层（tier）四选一，标准是「不报会怎样」，不是「重不重要」：
- 必报：不报这项业务就没有保护，且没有更省的替代路径。允许超过 2 类，
  但每一类都要在 reason 里写清不报的后果（成品裸奔 / 无法对外授权 / 被同行抢注等）。
- 应报：有真实业务，但延后一两年能补，不致命。
- 问客户：原话提到了，但无法判断是否真在做（「配套」「可能」「以后」）。
  这类不写建议，转成 questions 里的一条，问客户做不做。
- 防御：业务不做或只沾边，纯粹因为同群便宜才顺带占位，不计入推荐。
最小集最多 2 个；超出的**必选配套类**放进 `minimal_set.also_if`，写清"在什么情况下必须加"。
"""

# 形态兜底：模型习惯按「卖什么服务」判类，会漏掉交付物本身的形态。
# 实测 C008 漏 16 类（原话有「品牌画册、物料设计等印刷品呈现」）、
# C009 漏 40 类（原话有「3D 打印定制」）和 14 类（原话有「饰品形态的佛具」）。
# brief 本身是业务动作清单，每条都是「在做的事」，出现形态词即视为已落地。
# 这里用确定性规则补，不依赖模型每次都想起来。
SHAPE_RULES = (
    (40, ("3D打印", "3d打印", "3D 打印", "三维打印", "来图定制", "丝网印刷"),
     ("4015", "4005"), ("定制", "打印", "加工", "定制生产"), "定制加工"),
    (16, ("画册", "宣传册", "印刷品", "物料设计", "宣传单", "传单"),
     ("1605", "1606", "1607"), ("印刷", "图画", "出版物", "纸制品"), "纸制品/印刷品"),
    (14, ("饰品", "首饰", "珠宝", "琥珀", "墨玉", "贵金属"),
     ("1403",), ("首饰", "珠宝", "贵金属", "宝石", "装饰品"), "饰品/贵金属"),
)


def _apply_shapes(conn, classes: list[dict], brief: str,
                  problems: list[str]) -> list[dict]:
    """把 brief 里已落地的交付形态，补成对应的类；类已存在则补足群。

    之前只补「没判到的类」，但模型常常判对了类、选错了群
    （金玺秘藏的 40 类判成 4001/4005，实际金标是 4015「单一服务」），
    这时整类跳过反而错过了纠正机会。
    """
    if not brief:
        return classes
    picked = {c["class_no"] for c in classes}
    for cn, kws, group_ids, focus, label in SHAPE_RULES:
        hit = next((k for k in kws if k in brief), None)
        if not hit:
            continue
        valid = {g["group_no"] for g in catalog.get_groups(conn, cn)}
        gs = [{"group_no": g, "why": f"原话提到「{hit}」，属{label}形态"}
              for g in group_ids if g in valid]
        if not gs:
            continue

        if cn in picked:
            for c in classes:
                if c["class_no"] != cn:
                    continue
                have = {g["group_no"] for g in c.get("groups") or []}
                add = [g for g in gs if g["group_no"] not in have]
                if add:
                    c.setdefault("groups", []).extend(add)
                    # 形态群是交付物本身，优先级最高，排到最前
                    c["groups"].sort(key=lambda x: x["group_no"] not in group_ids)
                    problems.append(
                        f"{cn} 类补群 {'、'.join(g['group_no'] for g in add)}"
                        f"（原话：{hit}，{label}形态）")
            continue

        ev = ""
        for line in brief.splitlines():
            line = line.strip()
            if hit in line and len(line) >= 6:
                ev = line[:120]
                break
        if not ev:
            continue
        classes.append({
            "class_no": cn,
            "tier": "应报",
            "confidence": "中",
            "evidence": ev,
            "reason": f"原话出现「{hit}」，{label}形态已落地，交付物本身需要覆盖该类",
            "focus": list(focus),
            "groups": gs,
        })
        problems.append(f"{cn} 类由形态规则补入（原话：{hit}）")
    return classes


def build_messages(profile: dict, context_l1: str,
                   known_role: str | None = None) -> list[dict]:
    parts = [
        "## 客户业务描述（原话，不可改写）",
        profile.get("raw", ""),
        "",
        "## 结构化画像（已剔除渠道词，载体已留痕）",
        "```json",
        json.dumps(profile, ensure_ascii=False, indent=1),
        "```",
    ]
    if known_role:
        parts += ["", f"## 已知信息：客户角色为「{known_role}」"]
    parts += [
        "",
        "## 分类表上下文（官方口径：类名 + 类似群名 + 项数）",
        context_l1,
        "",
        "请按协议输出 JSON。不要提问，不确定的写成 assumptions。",
    ]
    return [
        {"role": "system", "content": PROTOCOL},
        {"role": "user", "content": "\n".join(parts)},
    ]


def sanitize(conn, data: dict, brief: str = "") -> tuple[dict, list[str]]:
    """把模型输出里不符合事实的部分剔掉，并如实记录。

    brief 给定时启用证据闸门：每个类都必须能引用客户原话，否则整类剔除。
    """
    problems: list[str] = []

    role = str(data.get("role", "")).strip()
    answers = data.get("answers") or {}

    classes = []
    for c in data.get("classes", []):
        try:
            cn = int(c.get("class_no"))
        except (TypeError, ValueError):
            problems.append(f"类号非法，已剔除：{c.get('class_no')}")
            continue
        if not 1 <= cn <= 45:
            problems.append(f"类号越界 {cn}，已剔除")
            continue

        conf = c.get("confidence")
        if conf not in CONFIDENCE:
            problems.append(f"{cn} 类置信度「{conf}」不合规，降为弱")
            conf = "弱"
        tier = c.get("tier")
        tier = TIER_ALIAS.get(tier, tier)
        if tier not in TIERS:
            problems.append(f"{cn} 类分层「{tier}」不合规，归入应报")
            tier = "应报"

        ev = str(c.get("evidence", "")).strip()
        if brief:
            level, why = check_evidence(ev, brief)
            if level == "hard" and tier in ("必报", "应报"):
                rescued = _rescue_evidence(c.get("focus") or [], brief)
                if rescued:
                    lv2, why2 = check_evidence(rescued, brief)
                    if lv2 != "hard":
                        problems.append(f"{cn} 类证据引错，已用原句替代：{rescued[:40]}")
                        ev, level, why = rescued, lv2, why2
            if level == "hard":
                problems.append(f"{cn} 类证据不成立（{why}），整类剔除")
                continue
            if level == "soft":
                # 证据可疑只是「引的原句不够硬」，不代表这类业务不存在。
                # 之前降到「备选」还留在推荐里；改四层后若降到「问客户」，
                # 等于把真该报的类踢出推荐，客户永远看不到——所以只降置信度。
                problems.append(f"{cn} 类证据可疑（{why}），已降为应报/弱")
                tier, conf = "应报", "弱"

        valid_groups = {g["group_no"] for g in catalog.get_groups(conn, cn)}
        groups = []
        for g in c.get("groups", []):
            gn = str(g.get("group_no", "")).strip()
            if gn not in valid_groups:
                problems.append(f"{cn} 类群组 {gn} 不存在，已剔除")
                continue
            groups.append({"group_no": gn, "why": str(g.get("why", "")).strip()})
        if not groups:
            problems.append(f"{cn} 类无有效群组，整类剔除")
            continue

        classes.append({
            "class_no": cn,
            "tier": tier,
            "confidence": conf,
            "evidence": ev,
            "reason": str(c.get("reason", "")).strip(),
            "focus": [str(x) for x in (c.get("focus") or [])][:8],
            "groups": groups,
        })

    if not classes:
        raise ValueError("模型没有给出任何有效类别")

    # 必报类不设上限——上限由 minimal_set 表达。
    # 旧口径把「核心」限死在 2 个，逼得多出来的一律降级；
    # 但商品+渠道+加工这类真闭环就是 3 类，降级后客户会以为第三类可选。
    must = [c for c in classes if c["tier"] == "必报"]
    if len(must) > 4:
        problems.append(f"必报类有 {len(must)} 个，偏多，建议人工复核是否混进了应报")

    ms = data.get("minimal_set") or {}
    ms_classes = []
    picked = {c["class_no"] for c in classes}
    for x in (ms.get("classes") or []):
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n in picked and n not in ms_classes:
            ms_classes.append(n)
    if not ms_classes:
        ms_classes = [c["class_no"] for c in classes if c["tier"] == "核心"]
        problems.append("未给出最小集，已按核心类回填")
    if len(ms_classes) > MINIMAL_MAX:
        problems.append(f"最小集超过 {MINIMAL_MAX} 个，已截断")
        ms_classes = ms_classes[:MINIMAL_MAX]

    # 配套类：最小集只有两个名额，装不下的必选项放这里，写成「什么情况下必须加」
    also_if = []
    seen_also = set(ms_classes)
    for a in (ms.get("also_if") or []):
        try:
            n = int(a.get("class_no"))
        except (TypeError, ValueError):
            continue
        if n not in picked or n in seen_also:
            continue
        seen_also.add(n)
        also_if.append({"class_no": n, "when": str(a.get("when", "")).strip()})
    also_if = also_if[:3]

    excluded = []
    for e in data.get("excluded", []):
        try:
            cn = int(e.get("class_no"))
        except (TypeError, ValueError):
            continue
        excluded.append({"class_no": cn, "reason": str(e.get("reason", "")).strip()})
    if not excluded:
        problems.append("排除清单为空——这套输出缺少「为什么不是」的部分")

    overlap = picked & {e["class_no"] for e in excluded}
    if overlap:
        # 同时出现在推荐与排除里，按「推荐优先」处理：从排除表里删掉。
        problems.append(f"同一类既在推荐又在排除：{sorted(overlap)}，已从排除表移除")
        excluded = [e for e in excluded if e["class_no"] not in overlap]

    gaps = []
    for g in data.get("gaps", []):
        try:
            gaps.append({
                "class_no": int(g.get("class_no")),
                "action": str(g.get("action", "")).strip(),
                "item": str(g.get("item", "")).strip(),
                "why": str(g.get("why", "")).strip(),
            })
        except (TypeError, ValueError):
            continue

    assumptions = []
    for a in data.get("assumptions", []):
        a = a if isinstance(a, dict) else {"assumption": str(a)}
        assumptions.append({
            "assumption": str(a.get("assumption", "")).strip(),
            "basis": str(a.get("basis", "")).strip(),
            "if_wrong": str(a.get("if_wrong", "")).strip(),
        })
    if not assumptions:
        problems.append("没有给出任何假设——等于把不确定性藏起来了")

    classes = _apply_shapes(conn, classes, brief, problems)

    # 形态补进来的类，若模型原先把它排除了，以「已落地」为准，从排除表移除
    all_picked = {c["class_no"] for c in classes}
    if any(e["class_no"] in all_picked for e in excluded):
        problems.append(
            f"形态规则补回的类 {sorted({e['class_no'] for e in excluded} & all_picked)} "
            f"已从排除表移除")
        excluded = [e for e in excluded if e["class_no"] not in all_picked]

    # 问客户：分层靠 inference 判不出「做不做」的类，转成一句一句的问法。
    # 模型主动给的最好；没给就按 tier=问客户 的类自动生成兜底问句。
    questions = []
    for q in data.get("questions") or []:
        q = q if isinstance(q, dict) else {"ask": str(q)}
        ask = str(q.get("ask", "")).strip()
        if not ask:
            continue
        try:
            cn = int(q.get("class_no")) if q.get("class_no") else None
        except (TypeError, ValueError):
            cn = None
        questions.append({"class_no": cn, "ask": ask})
    asked = {q["class_no"] for q in questions if q["class_no"]}
    for c in classes:
        if c["tier"] == "问客户" and c["class_no"] not in asked:
            questions.append({
                "class_no": c["class_no"],
                "ask": f"第 {c['class_no']} 类（{c.get('reason', '')[:24]}）"
                       f"这件事你现在实际在做吗？",
            })

    return {
        "role": role,
        "answers": answers,
        "minimal_set": {"classes": ms_classes,
                        "also_if": also_if,
                        "reason": str(ms.get("reason", "")).strip()},
        "classes": classes,
        "questions": questions,
        "excluded": excluded,
        "gaps": gaps,
        "assumptions": assumptions,
    }, problems


def vote(runs: list[dict]) -> dict:
    """多次采样投票。

    实测：同一输入、temperature=0，三次运行的类别集合可以是
    {35,41,42,45} / {35,41,42,16,25,28,29,30} / {35,41,42}。
    单次结论不可信，按出现频次聚合：过半保留，全票为强。

    注意：投票压得住随机噪声，压不住系统性错误——每次都推错的那个类，
    会以全票通过。所以评测必须同时看「重跑一致率」和「与实际是否相符」。
    """
    n = len(runs)
    need = (n + 1) // 2

    cls_hits: dict[int, list[dict]] = {}
    for r in runs:
        for c in r.get("classes", []):
            cls_hits.setdefault(c["class_no"], []).append(c)

    classes = []
    for cn, occ in sorted(cls_hits.items()):
        if len(occ) < need:
            continue
        groups: dict[str, dict] = {}
        for c in occ:
            for g in c.get("groups", []):
                groups.setdefault(g["group_no"], g)
        focus: list[str] = []
        for c in occ:
            for f in c.get("focus", []):
                if f not in focus:
                    focus.append(f)
        conf = "强" if len(occ) == n else ("中" if len(occ) * 2 > n else "弱")
        tiers = [c.get("tier") for c in occ if c.get("tier") in TIERS]
        tier = max(set(tiers), key=tiers.count) if tiers else "备选"
        classes.append({
            "class_no": cn,
            "tier": tier,
            "confidence": conf,
            "reason": max((c.get("reason", "") for c in occ), key=len),
            "focus": focus[:8],
            "groups": [groups[k] for k in sorted(groups)],
            "votes": f"{len(occ)}/{n}",
        })

    # 核心不超过 2 个（投票后可能又超）
    cores = [c for c in classes if c["tier"] == "核心"]
    for c in cores[MINIMAL_MAX:]:
        c["tier"] = "建议"

    kept = {c["class_no"] for c in classes}

    ms_votes: dict[int, int] = {}
    for r in runs:
        for x in (r.get("minimal_set") or {}).get("classes", []):
            if x in kept:
                ms_votes[x] = ms_votes.get(x, 0) + 1
    ms = [cn for cn, v in sorted(ms_votes.items(), key=lambda kv: -kv[1])
          if v >= need][:MINIMAL_MAX]
    if not ms:
        ms = [c["class_no"] for c in classes if c["tier"] == "核心"][:MINIMAL_MAX]
    ms_reason = max((r.get("minimal_set", {}).get("reason", "") for r in runs), key=len)

    # 配套类投票：同一个类被过半样本点名才算，取最长的那句触发条件
    also_hits: dict[int, list[str]] = {}
    for r in runs:
        for a in (r.get("minimal_set") or {}).get("also_if", []):
            if a["class_no"] in kept and a["class_no"] not in ms:
                also_hits.setdefault(a["class_no"], []).append(a.get("when", ""))
    also_if = [{"class_no": cn, "when": max(ws, key=len)}
               for cn, ws in sorted(also_hits.items()) if len(ws) >= need][:3]

    exc_hits: dict[int, list[str]] = {}
    for r in runs:
        for e in r.get("excluded", []):
            if e["class_no"] in kept:
                continue
            exc_hits.setdefault(e["class_no"], []).append(e.get("reason", ""))
    excluded = [{"class_no": cn, "reason": max(rs, key=len), "votes": f"{len(rs)}/{n}"}
                for cn, rs in sorted(exc_hits.items()) if len(rs) >= need]

    gap_hits: dict[tuple, dict] = {}
    for r in runs:
        for g in r.get("gaps", []):
            key = (g["class_no"], g.get("item", ""))
            gap_hits.setdefault(key, {"g": g, "n": 0})
            gap_hits[key]["n"] += 1
    gaps = [v["g"] for k, v in sorted(gap_hits.items()) if v["n"] >= need]

    assumptions: list[dict] = []
    seen = set()
    for r in runs:
        for a in r.get("assumptions", []):
            key = a.get("assumption", "")
            if key and key not in seen:
                seen.add(key)
                assumptions.append(a)

    order = {t: i for i, t in enumerate(TIERS)}
    classes.sort(key=lambda c: (order.get(c["tier"], 9), -int(c.get("votes", "0/1").split("/")[0])))

    # 问题也要投票：被过半样本问过、且这个类最终留下的，才保留问题
    q_hits: dict[int, list[str]] = {}
    for r in runs:
        for q in r.get("questions") or []:
            cn = q.get("class_no")
            if cn is None or cn not in kept:
                continue
            q_hits.setdefault(cn, []).append(q.get("ask") or "")
    questions = [{"class_no": cn, "ask": max(qs, key=len)}
                 for cn, qs in sorted(q_hits.items()) if len(qs) >= need]
    have_q = {q["class_no"] for q in questions}
    for c in classes:
        if c["tier"] == "问客户" and c["class_no"] not in have_q:
            questions.append({"class_no": c["class_no"],
                              "ask": f"你是否真的会做第 {c['class_no']} 类的业务？"})

    return {
        "role": max((r.get("role", "") for r in runs), key=len),
        "answers": runs[0].get("answers", {}),
        "minimal_set": {"classes": ms, "also_if": also_if, "reason": ms_reason},
        "classes": classes,
        "questions": questions,
        "excluded": excluded,
        "gaps": gaps,
        "assumptions": assumptions[:6],
        "stability": {"runs": n, "threshold": need,
                      "class_votes": {cn: len(o) for cn, o in sorted(cls_hits.items())}},
    }
