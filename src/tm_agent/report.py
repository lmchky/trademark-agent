"""把判类、选品、筛查三层结果合成一份可直接发给客户的建议书。

设计原则：
1. 客户视角——「双要件」这类内部术语必须翻译成「名称近似」「商品类似」。
2. 缺数据就说缺，不粉饰；不知道的一律标「待核」，不用概率糊弄。
3. 同一模板既出初稿（只有类目建议）也出终稿（含风险结论）。
"""
from __future__ import annotations

from datetime import date

LEVEL = {
    "red": ("高风险", "不建议直接申报"),
    "yellow-group": ("中风险", "同群不同项，可尝试但要逐项核"),
    "yellow-name": ("待核", "名称近似成立，商品要件尚未核实"),
    "yellow-product": ("中风险", "商品冲突，换群或砍项可解"),
    "green-name": ("低风险", "可申报"),
    "green": ("低风险", "可申报"),
    "unknown": ("未核", "缺少检索数据"),
}

TIER_ORDER = {"必报": 0, "应报": 1, "问客户": 2, "防御": 3,
              # 旧 route 文件的写法，映射到新分层，不用重跑也能出报告
              "核心": 0, "主力": 1, "建议": 1, "备选": 2}
CONF_ORDER = {"强": 0, "较强": 0, "中": 1, "弱": 2}
TIER_ALIAS = {"核心": "必报", "主力": "应报", "建议": "应报", "备选": "应报"}

# 商标注册官费（网上申请）一个类 270 元，每类 10 个项目以内不另收费。
FEE_PER_CLASS = 270

# 最常被漏报的延伸形态。类别漏报不会报错，只会让这块业务长期没有保护。
EXTEND_CHECK = [
    "| 如果你还做这些 | 建议加报 | 典型项目 |",
    "| --- | --- | --- |",
    "| 印刷、喷绘、材料加工、定制生产 | 40 类 | 4011 丝网印刷、4015 定制 3D 打印 |",
    "| 首饰、挂件、摆件、贵金属制品 | 14 类 | 1403 珠宝首饰 |",
    "| 画框、装裱、装饰工艺品 | 20 类 | 2004 画框、2006 工艺品 |",
    "| 对外开课、培训、训练营 | 41 类 | 4101 教育、培训 |",
    "| 已上线 App / 小程序 / 可下载内容 | 9 类 | 0901 可下载软件 |",
    "| 对外提供软件、平台、技术服务 | 42 类 | 4220 计算机软件设计与开发 |",
    "| 服装、鞋帽、文创服饰 | 25 类 | 2501 服装 |",
    "| 茶叶、食品、保健食品 | 30 类 | 3002 茶 |",
    "| 替他人代理知识产权、版权许可 | 45 类 | 4506 知识产权许可 |",
    "| 门店零售、连锁加盟 | 35 类 | 3503 替他人推销、3502 特许经营管理 |",
]


def _fmt_items(items, limit=12):
    """分开列：真相关的项，和为了凑数塞进去的补位项。"""
    if not items:
        return ["（暂无）"], []
    real = [i for i in items if not i.get("fill")]
    fill = [i for i in items if i.get("fill")]

    lines, cur = [], None
    for it in real[:limit]:
        g = it.get("group_no", "")
        if g != cur:
            lines.append(f"  - **{g}**：{it['name']}")
            cur = g
        else:
            lines[-1] += f"、{it['name']}"
    if len(real) > limit:
        lines.append(f"  - …另有 {len(real) - limit} 项")
    if not lines:
        lines = ["  （无真正命中的项目）"]

    flines = []
    cur = None
    for it in fill[:limit]:
        g = it.get("group_no", "")
        if g != cur:
            flines.append(f"  - **{g}**：{it['name']}")
            cur = g
        else:
            flines[-1] += f"、{it['name']}"
    return lines, flines


def _succ(hit):
    """成功率三档：高 / 较高 / 中。

    只反映「最近似的 10 件在先商标里，有几件落在你要报的群」。
    不设「低」档——报就有机会，标低等于劝退客户。
    """
    if hit is None:
        return "待核"
    if hit == 0:
        return "高"
    if hit <= 2:
        return "较高"
    return "中"


def build(cand: str, brief: str, route: dict, lists: dict, screens: dict,
          meta: dict | None = None, risks: dict | None = None) -> str:
    """route: 判类结果；lists: assemble 结果；screens: {类号: screen 结果}
    risks: build_risk 的输出（含每类的 level/hit/conflicts）"""
    meta = meta or {}
    risks = (risks or {}).get("classes") or {}
    today = meta.get("today") or date.today().isoformat()
    data_date = meta.get("data_date") or "未知"

    all_classes = route.get("classes", [])

    def tier_of(c: dict) -> str:
        t = c.get("tier", "")
        return TIER_ALIAS.get(t, t) or "应报"

    classes = sorted([c for c in all_classes if tier_of(c) in ("必报", "应报")],
                     key=lambda c: (TIER_ORDER.get(tier_of(c), 9),
                                    CONF_ORDER.get(c.get("confidence"), 9)))
    asking = [c for c in all_classes if tier_of(c) == "问客户"]
    defensive = [c for c in all_classes if tier_of(c) == "防御"]
    lm = {c["class_no"]: c for c in (lists.get("classes") or [])}

    L: list[str] = []
    L.append(f"# 商标注册建议书 · 「{cand}」")
    L.append("")
    L.append(f"- 出具日期：{today}")
    L.append(f"- 官方数据基准日：{data_date}")
    L.append(f"- 业务描述：{brief.strip()[:300] if brief else '（未提供）'}")
    L.append("")

    # ---------- 一、结论摘要 ----------
    L.append("## 一、结论摘要")
    L.append("")
    if meta.get("minimal_set"):
        ms = meta["minimal_set"]
        L.append(f"**只报一到两类**：建议 {'、'.join(str(x) + ' 类' for x in ms['classes'])}")
        if ms.get("reason"):
            L.append(f"> {ms['reason']}")
        L.append("")

    rows = ["| 类别 | 定位 | 成功率 | 在先近似 |", "| --- | --- | --- | --- |"]
    for c in classes:
        cn = c["class_no"]
        rk = risks.get(str(cn)) or {}
        if rk.get("hit") is not None:
            succ = rk.get("level") or _succ(rk["hit"])
            if rk.get("near_hit") is not None:
                note = f"{rk['hit']} 件同群，{rk['near_hit']} 件名称近似"
                if rk.get("unknown"):
                    note += f"，{rk['unknown']} 件未读到图"
            else:
                note = f"最近似 10 件里 {rk['hit']} 件同群"
        elif rk.get("note"):
            succ, note = "待核", rk["note"]
        else:
            succ, note = "待核", "尚未检索"
        rows.append(f"| 第 {cn} 类 | {tier_of(c)} | {succ} | {note} |")
    for c in asking:
        rk = risks.get(str(c["class_no"])) or {}
        if rk.get("hit") is not None:
            rows.append(f"| 第 {c['class_no']} 类 | 待确认 | "
                        f"{rk.get('level') or _succ(rk['hit'])} "
                        f"| 最近似 10 件里 {rk['hit']} 件同群 |")
        else:
            rows.append(f"| 第 {c['class_no']} 类 | 待确认 | 待核 | 尚未检索 |")
    L += rows + [""]
    L.append("> **必报**＝不报这项业务就没保护；**应报**＝有业务，延后能补。"
             "成功率按「最近似的 10 件在先商标中，**名称近似且商品同群**的件数」划分："
             "0 件＝高，1–2 件＝较高，3 件及以上＝中。"
             "**不设「低」档——报就有机会，撞得多只是要预留答辩与分割方案。**"
             "名称和商品两个要件同时成立才算障碍：光同名但商品不类似，不构成；"
             "光同群但名称不像，也不构成。")
    L.append("")

    # ---------- 官费 ----------
    n_min = len((meta.get("minimal_set") or {}).get("classes") or [])
    n_hard = len(classes)
    n_all = n_hard + len(asking)
    if n_all:
        parts = [f"报满推荐的 {n_all} 类：**{n_all * FEE_PER_CLASS} 元**"]
        if n_min and 0 < n_min < n_all:
            parts.insert(0, f"只报最关键的 {n_min} 类：**{n_min * FEE_PER_CLASS} 元**")
        elif n_hard and n_hard < n_all:
            parts.insert(0, f"必报 + 应报共 {n_hard} 类：**{n_hard * FEE_PER_CLASS} 元**")
        L.append("**官费预估**（网上申请，每类 "
                 f"{FEE_PER_CLASS} 元）——" + "；".join(parts) + "。")
        L.append("")
        L.append(f"> 按类计费，一标多类也是每类 {FEE_PER_CLASS} 元；每类 10 个商品/服务项目"
                 f"以内不另收费，超出部分按官方标准加收。不含代理费。")
        L.append("")

    if asking:
        L.append("**这几类要先问你**（预选方案已经按「假设做」备好了，你答一声就能直接用）：")
        L.append("")
        qmap = {q["class_no"]: q["ask"] for q in (route.get("questions") or [])
                if q.get("class_no")}
        for c in asking:
            ask = qmap.get(c["class_no"]) or f"第 {c['class_no']} 类这件事现在实际在做吗？"
            L.append(f"- **第 {c['class_no']} 类**：{ask}")
        L.append("")
    if defensive:
        L.append("**防御性占位**（业务不做，只因同群便宜才顺手占）："
                 + "、".join(f"第 {c['class_no']} 类" for c in defensive)
                 + "。预算紧可以直接删。")
        L.append("")

    # ---------- 二、逐类建议 ----------
    L.append("## 二、逐类建议")
    L.append("")
    for c in classes + asking:
        cn = c["class_no"]
        is_ask = tier_of(c) == "问客户"
        L.append(f"### 第 {cn} 类 · {tier_of(c)}"
                 f"（把握度 {c.get('confidence', '—')}）"
                 + ("　⚠️ 待你确认后再定" if is_ask else ""))
        L.append("")
        if is_ask:
            q = {x["class_no"]: x["ask"] for x in (route.get("questions") or [])
                 if x.get("class_no")}.get(cn)
            if q:
                L.append(f"**先回答这个问题**：{q}")
                L.append("")
            L.append("> 下面的项目是**假设这项业务要做**预选的，"
                     "答「不做」就整类删掉，答「做」可直接用。")
            L.append("")
        L.append(f"**为什么报这一类**：{c.get('reason', '—')}")
        L.append("")

        groups = c.get("groups") or []
        if groups:
            L.append("**重点类似群**：" + "、".join(
                f"{g['group_no']}（{g.get('why', '')}）" for g in groups))
            L.append("")

        if c.get("focus"):
            L.append("**业务关键词**：" + "、".join(c["focus"]))
            L.append("")

        lst = lm.get(cn)
        if lst and lst.get("items"):
            ext = [i for i in lst["items"] if i.get("kind") == "延伸"]
            real, fill = _fmt_items([i for i in lst["items"] if i.get("kind") != "延伸"])
            n_real = sum(1 for i in lst["items"]
                         if not i.get("fill") and i.get("kind") != "延伸")
            n_fill = sum(1 for i in lst["items"] if i.get("fill"))
            L.append(f"**建议申报项目（{n_real} 项命中）**：")
            L += real
            L.append("")
            if ext:
                L.append(f"*以下 {len(ext)} 项落在同类的**相邻群**，"
                         f"是同域防御位，业务不做可以删，不影响主群覆盖：*")
                for it in ext:
                    L.append(f"  - **{it.get('group_no','')}**：{it['name']}"
                             f"（防御位）")
                L.append("")
            if fill:
                L.append(f"*以下 {n_fill} 项是为了凑满 "
                         f"{lst.get('per_class', 10)} 项补进来的，与业务无关，"
                         f"**建议删除，不要报**：*")
                L += fill
                L.append("")

        rk = risks.get(str(cn)) or {}
        if rk.get("hit"):
            L.append(f"**在先近似（最近似的 10 件里，有 {rk['hit']} 件落在你拟报的类似群）**：")
            L.append("")
            L.append("| 商标图 | 图上文字 | 名称判定 | 申请号 | 申请人 | 申请日 | 与你重叠 |")
            L.append("| --- | --- | --- | --- | --- | --- | --- |")
            for h in (rk.get("conflicts") or [])[:8]:
                pic = f"![]({h['thumb']})" if h.get("thumb") else "—"
                txt = h.get("ocr") or "—"
                vd = h.get("name_verdict") or "未识别"
                if vd in ("相同", "字序颠倒"):
                    mark = "**撞车** · "
                elif vd in ("被包含", "包含对方", "仅一字之差", "首字相同"):
                    mark = "**近似** · "
                elif vd == "未识别":
                    mark = ""
                else:
                    mark = ""
                L.append(f"| {pic} | {txt} | {mark}{vd} | {h['app_no']} | "
                         f"{(h.get('applicant') or '—')[:14]} | "
                         f"{h.get('date') or '—'} | "
                         f"{' '.join(h['overlap'])} |")
            L.append("")
            L.append("**判定规则**：名称相同或近似 + 商品类似，两个要件同时成立才构成障碍。"
                     "上表「名称判定」是按图上文字自动比对的结果；「与你重叠」是商品这一侧的要件。"
                     "同类但不同群、面对的是不同消费者，一般不判类似——那种即使同名也不构成障碍。"
                     "同群只说明「可能类似」，还要看具体项目是否相同或类似。")
            L.append("")
            L.append("图上文字是机器识别的，生僻字可能认错（如「开」被识成「π」）。"
                     "标「未识别」的是没抓到图的件，按「可能近似」保守计入档位，需要你按申请号查。")
            L.append("")
            L.append("这些不是「避开就完事」——业务要落地就得贴着占，"
                     "但要预留驳回后的分割、答辩或换名方案。")
            L.append("")
        elif rk.get("hit") == 0:
            L.append("**在先近似**：最近似的 10 件里，没有落在你拟报群的在先商标。")
            L.append("")

        sc = screens.get(str(cn)) or screens.get(cn)
        if sc:
            lv, note = LEVEL.get(sc["overall"], ("未核", ""))
            L.append(f"**近似检索结论：{lv}** —— {sc['headline']}")
            L.append("")
            if sc.get("hits"):
                L.append("在先障碍：")
                for h in sc["hits"][:6]:
                    no = f"（申请号 {h['appno']}）" if h.get("appno") else ""
                    L.append(f"- 「{h['name']}」{no} —— {h['why']}")
                L.append("")
            if sc.get("actions"):
                L.append("**建议动作**：" + "；".join(sc["actions"]))
                L.append("")
        elif not rk:
            L.append("**近似检索**：尚未进行。需按工单检索后再定风险等级。")
            L.append("")

    # ---------- 三、限制 ----------
    L.append("## 三、结论的边界")
    L.append("")
    L.append(f"1. 检索基于商标局公开数据，基准日 {data_date}，此后新申请未纳入。")
    L.append("2. 本次检索仅覆盖**汉字**近似；拼音、英文、图形近似未纳入，"
             "实际驳回中拼音近似占比不低（如「金玺」与「金喜」），需另行检索。")
    L.append("3. 检索范围是相似度排序的**前 10 名**，超出部分未逐一比对。")
    L.append("4. **在先商标的名称未纳入自动比对**——检索接口不返回名称字段，"
             "只给申请号、类似群、申请日、申请人和缩略图。名称是否近似由人工核验，"
             "见第二节每类的核验清单。")
    L.append("5. 本意见基于现行审查口径的经验判断，**不构成核准承诺**；"
             "最终以商标局审查结论为准。")
    L.append("")

    # ---------- 四、延伸形态自查 ----------
    L.append("## 四、延伸形态自查")
    L.append("")
    L.append("下面这些是同类客户最常被漏报的形态。**实际在做就要加报**——"
             "类别漏报不报错，只会让这块业务长期没有保护。")
    L.append("")
    L += EXTEND_CHECK
    L.append("")

    # ---------- 五、下一步 ----------
    L.append("## 五、下一步")
    L.append("")
    L.append("1. 先确认申报类别与项目清单（本文件第二节）。")
    L.append("2. 对标注「待核」的类别，按检索工单补充近似检索。")
    L.append("3. 高风险类别确认是否换群、砍项，或调整商标方案。")
    L.append("")

    return "\n".join(L)


def build_name_block(cand: str, result: dict, brief: str = "",
                     today: str | None = None) -> str:
    """名字本身过不了规则时出的短报告：不排类别，只讲为什么不能报、怎么改。"""
    today = today or date.today().isoformat()
    findings = result.get("findings") or []
    blocks = [f for f in findings if f["level"] == "block"]
    warns = [f for f in findings if f["level"] == "warn"]
    infos = [f for f in findings if f["level"] == "info"]

    L: list[str] = []
    L.append(f"# 商标注册初步意见 · 「{cand}」")
    L.append("")
    L.append(f"- 出具日期：{today}")
    if brief:
        L.append(f"- 业务描述：{brief.strip()[:300]}")
    L.append("")

    if blocks:
        only_agency = all(f["rule"] == "B8" for f in blocks)
        if only_agency:
            L.append("## 结论：名称本身没问题，但申请主体不能报这些类")
            L.append("")
            L.append("> 商标法第 25 条：商标代理机构除对其代理服务申请注册商标外，"
                     "不得申请注册其他商标。这是按**申请人身份**拦的，"
                     "跟名字长什么样无关——换主体就能报，换名字没用。")
        else:
            L.append("## 结论：不建议申报")
            L.append("")
            L.append("> 这个名字存在《商标法》上的**绝对障碍**——"
                     "报几个类、选多少项目都绕不过去，审查员不看商品直接驳。"
                     "先改名字，再谈类别规划。")
    elif any(f["rule"].startswith("A3.") and f["rule"] in ("A3.1", "A3.2", "A3.3")
             for f in warns):
        L.append("## 结论：显著性不足，大概率被驳")
        L.append("")
        L.append("> 这个名字整体在描述商品本身，审查员认不出「这是谁的牌子」，"
                 "按第 17 条直接驳。法律上留了一条路——"
                 "**经使用取得显著特征可以注册**，但那需要有销售、广告、"
                 "持续使用的证据，新品牌通常拿不出来。")
        L.append("")
        L.append("> 实务建议：先换一个与商品无关的独创词。"
                 "坚持要用原名，就先做两年使用、攒够证据再报。")
    else:
        L.append("## 结论：可以申报，但有需要先确认的地方")
        L.append("")
        L.append("> 规则层面没有发现禁用情形，但下列问题会影响注册结果，"
                 "建议逐条确认后再报。")
    L.append("")

    if blocks:
        L.append("## 一、为什么不能报")
        L.append("")
        for f in blocks:
            L.append(f"### {f['law']}　命中「{f['hit']}」")
            L.append("")
            L.append(f["msg"])
            L.append("")
            if f.get("fix"):
                L.append(f"**怎么处理**：{f['fix']}")
                L.append("")

    if warns:
        L.append(f"## {'二' if blocks else '一'}、需要确认的问题")
        L.append("")
        for f in warns:
            L.append(f"- **{f['law']}**　命中「{f['hit']}」：{f['msg']}")
            if f.get("fix"):
                L.append(f"  - 建议：{f['fix']}")
        L.append("")

    if infos:
        L.append("## 提示")
        L.append("")
        for f in infos:
            L.append(f"- {f['law']}　「{f['hit']}」：{f['msg']}")
        L.append("")

    L.append("## 规则判不了、需要人工看的")
    L.append("")
    L.append("下面的问题靠词库和规则判不出来，必须有人看图样、查档案：")
    L.append("")
    from .namecheck import RULE_GAPS
    for g in RULE_GAPS:
        L.append(f"- {g}")
    L.append("")

    L.append("## 下一步")
    L.append("")
    if blocks:
        if all(f["rule"] == "B8" for f in blocks):
            L.append("1. 换一个非商标代理主体（经营范围不含商标代理）来申请，"
                     "名称和类别方案可以照常做。")
            L.append("2. 如果客户只有代理公司这一个主体，这些类别就无法申请。")
            L.append("3. 第 45 类的代理服务，本主体可以正常申请。")
        else:
            L.append("1. 按上面的处理意见改名，改完重新做一次名称筛查。")
            L.append("2. 名称通过后，再进入类别规划与近似检索。")
            L.append("3. 如客户坚持要用原名，明确告知：这是绝对驳回理由，"
                     "报任何类别都拿不到注册证，代理机构也有法定告知义务。")
    else:
        L.append("1. 逐条确认上面的问题，尤其是显著性相关的表述。")
        L.append("2. 确认后进入类别规划与近似检索。")
        L.append("3. 若涉及宗教、地名第二含义等判断，建议人工复核后再答复客户。")
    L.append("")

    return "\n".join(L)


def build_plan(cand: str, route: dict, data_date: str = "未知") -> dict:
    """生成检索工单：该查哪些类、每类输入什么检索要素。"""
    checks = []
    for c in route.get("classes", []):
        tier = c.get("tier")
        priority = "P0" if tier == "核心" else ("P1" if tier == "主力" else "P2")
        groups = [g["group_no"] for g in (c.get("groups") or [])]
        terms = [cand]
        # 完整包含规则下，被我们包含的在先商标用全称查可能排不进前十，
        # 所以再补前 2 字、前 3 字各查一次。
        n = len(cand)
        for k in (2, 3):
            if k < n and cand[:k] not in terms:
                terms.append(cand[:k])
        checks.append({
            "cls": c["class_no"],
            "priority": priority,
            "groups": groups,
            "terms": terms,
            "note": "查询方式选「汉字」；若前 10 名里没有明显近似，再补查拼音",
        })
    return {"cand": cand, "data_date": data_date, "checks": checks,
            "how": "商标局 → 商标近似查询 → 填国际分类 + 检索要素 → 查询 → "
                   "逐个点开申请号，记录类似群与商品项目"}


def render_plan(plan: dict) -> str:
    L = [f"# 检索工单 · 「{plan['cand']}」", "",
         f"数据基准日：{plan['data_date']}", "", plan["how"], ""]
    for c in plan["checks"]:
        L.append(f"## {c['priority']} · 第 {c['cls']} 类")
        if c["groups"]:
            L.append(f"重点看这些群：{'、'.join(c['groups'])}")
        L.append("检索要素：" + "  →  ".join(c["terms"]))
        L.append(f"（{c['note']}）")
        L.append("")
    return "\n".join(L)
