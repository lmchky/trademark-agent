"""assemble：把 route 定下的类别与群组，展开成具体项目清单。

这一层几乎是纯查库，模型的角色被压到最小（只决定「哪几个群组 + 业务关键词」）。

选品原则（完整规格见 docs/assemble-criteria.md，改前先读）：
1. **单位是群，不是词。** 近似判定以类似群为基本单位，所以 10 个名额要摊到群上：
   每个相关群先占 1 项，余量才加回核心群。在同一个群里堆十个近义词，防不住别的群。
   这条是 2026-12-06 用 C004 本因内（已注册）对照出来的：客户 3 类覆盖 5 个群、
   35 类覆盖 6 个群，而旧算法只覆盖 2–3 个群。
2. **三类群分开对待。**
   - 命中群：群内有项目的强词命中 → 正常取最强的 1 项
   - 声明群：route 明确指定但文字未命中 → 取该群最强项，标 `声明`
   - 延伸群：`domain_extend.json` 里登记的同域防御位 → 取该群最强项，标 `延伸`，每类最多 2 个
3. **补位必须标。** 相关群凑不满 10 项时允许同群补位，但打 `补位` 标记，不冒充相关。
4. **群名不是业务词。** focus 里若出现某群名本身（如「蜂蜜蜂王浆营养食品」），
   先剔掉再排序——否则整个群会被这个群名拖过去。
"""

from __future__ import annotations

import json
from pathlib import Path

from . import catalog
from .config import DATA_DIR

MIN_GROUPS = 2
MAX_PER_GROUP = 4      # 单群上限。
                       # 2026-12-06 上午把它压到 3，结果是 16/35/20 三类只出 4–6 项，
                       # 与「每类尽量 10 项」的业务要求背离，已回调为 4。
                       # 同群近义变体仍由 _take 的近义去重拦住，不靠这条上限硬压。
MAX_EXTEND = 3         # 每类最多几个同域延伸群（C004 第 3 类实际是 2 命中 + 3 延伸）
STRONG_WEIGHT = 3      # 强词：短语级、指向明确（如「软件即服务」「知识产权」）
WEAK_WEIGHT = 1        # 弱词：泛词，只能辅助排序（如「软件」「信息」）

# 医药域守卫：群名属医药，但业务词里没有任何医药痕迹 → 整群剔除。
# 2026-12-06：35 类「批发」命中 3509「药品零售或批发服务」，给唐卡客户报出药品批发。
_MED_GROUP_HINTS = ("药品", "药用", "兽医", "卫生制剂")
_MED_FOCUS_HINTS = ("药", "医", "保健", "兽", "卫生", "临床", "诊疗")

# 跨域守卫：群名属这些领域，业务词完全没痕迹时整群剔除。
# 2026-12-06：20 类「装饰品」单字命中 2008「食品用塑料装饰品」，给唐卡客户报了食品装饰品。
_DOMAIN_GUARDS = (
    (("食品", "食用", "零食", "饮料"), ("食", "餐", "饮", "茶", "粮", "零食", "食品")),
    (("烟草", "香烟", "烟具"), ("烟", "烟草")),
    (("饲料", "肥料", "农药"), ("饲料", "肥料", "农药", "农")),
    (("炸药", "火药", "烟花", "爆竹"), ("炸药", "火药", "烟花", "爆竹")),
)

# 整群排除：群内全是同一类「特殊人群/特殊业态」，换同义词也躲不过，只能按群挡。
# 3504 是「演员、运动员、艺术家的商业管理」，卖货平台与知识产权服务都用不上。
_CLASS_GROUP_EXCLUDE = {
    "35": {"3504"},
}

# 类别级项名黑名单：整群不能排除（金标就落在该群里），但群内有些项与该行业无关。
# 45 类的 4501 是「私人安保」，IP 公司只可能用「个人背景调查」，不会用侦探/警卫/保镖。
_CLASS_EXCLUDE = {
    "45": ["侦探", "警卫", "寻人", "保镖", "保安", "消防", "殡仪", "婚介",
           "婚姻介绍", "收养", "监护", "开保险锁", "服装出租"],
    "14": ["宠物", "钟", "表芯", "眼镜"],
    "35": ["演员", "饭店", "餐饮", "兽医", "药用", "医疗用品"],
    # 40 类是「材料加工」大类，一个群横跨燃料、医药、半导体、水处理几十个行业，
    # 字面靠「加工」两字就能混进来（燃料加工 / 药材加工），必须按行业挡。
    "40": ["燃料", "能源", "发电", "石油", "天然气", "煤炭", "核", "放射性",
           "药材", "药物", "制药", "牙", "齿科", "畸齿", "义齿",
           "芯片", "集成电路", "半导体", "晶圆",
           "冷冻", "冷藏", "煎药", "水处理", "污水", "废水", "废物", "垃圾",
           "冶炼", "金属铸造", "焊接", "电镀", "喷涂", "尸体", "标本"],
}

_EXTEND_PATH = DATA_DIR / "assemble" / "domain_extend.json"
_EXPAND_PATH = DATA_DIR / "assemble" / "category_expand.json"
_MODE_PATH = DATA_DIR / "assemble" / "group_mode.json"


def _load_mode() -> dict[str, str]:
    if not _MODE_PATH.exists():
        return {}
    data = json.loads(_MODE_PATH.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _load_extend() -> dict[str, list[dict]]:
    if not _EXTEND_PATH.exists():
        return {}
    data = json.loads(_EXTEND_PATH.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _load_expand() -> dict[str, dict[str, list[str]]]:
    if not _EXPAND_PATH.exists():
        return {}
    data = json.loads(_EXPAND_PATH.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _expand(class_no: int, strong: list[str],
            expand_map: dict[str, dict[str, list[str]]]) -> list[str]:
    """品类展开：客户说「护肤」，申报要写「保湿霜、精华液、面膜」。

    这层映射是行业经验，放在配置里可复核，不让模型现编。
    只有 route 的业务词里含该品类键时才展开，避免无差别撒网。
    """
    out: list[str] = []
    for key, words in expand_map.get(str(class_no), {}).items():
        if any(key in f for f in strong):
            out += words
    seen: set[str] = set()
    uniq: list[str] = []
    for w in strong + out:
        if w and w not in seen:
            seen.add(w)
            uniq.append(w)
    return uniq


def _clean_focus(conn, class_no: int, focus: list[str]) -> tuple[list[str], list[str]]:
    """剔掉「其实是群名」的业务词。返回 (保留, 剔除)。

    只剔「比群名更长、把整条群名当业务描述」的词（≥5 字且不等于群名）。
    **与群名完全相同的词必须保留**——它通常就是该群的核心项目名，
    2026-12-06：35 类「为他人推销」= 3503 群名，被误剔后最核心的 350071
    「为他人推销」失去命中，被「电话市场营销」顶了上去。
    """
    gnames = [g["group_name"] or "" for g in catalog.get_groups(conn, class_no)]
    keep, dropped = [], []
    for f in focus:
        if not f:
            continue
        polluted = any(gn and len(f) >= 5 and f != gn and (f in gn or gn in f)
                       for gn in gnames)
        (dropped if polluted else keep).append(f)
    return keep, dropped


# 检索词常是复合词（「商标代理」），而规范项名是另一种写法（「与商标注册相关的
# 法律服务」），整词匹配会漏掉。剥掉通用后缀用词根再匹配一次，长度不足 2 字不剥，
# 避免「法律」这种词根把整个群都命中。
_SUFFIX = ("服务", "代理", "咨询", "管理", "许可", "辅助", "策划", "设计",
           "开发", "制作", "销售", "推广", "运营", "出品", "中介", "代理服务")

# 类目通名：在这些词上命中说明不了任何事，3 类里一半项目都带「化妆品」。
# 只在模型自己声明的群里认，别的群不许靠它入选。
_GENERIC = {
    "化妆品", "服装", "鞋", "帽", "食品", "药品", "保健品", "保健食品",
    "机械", "设备", "工具", "材料", "用品", "器具", "器材", "产品", "商品",
    "软件", "服务", "技术", "作品", "纸张", "家具", "玩具", "饮料", "酒",
    "医疗器械", "仪器", "装置", "配件", "辅料", "半成品", "原料",
}


def _word_hit(word: str, name: str) -> bool:
    if not word:
        return False
    # 规范项名里很少带空格（「为他人定制3D打印」），检索词却常写「3D 打印」，
    # 直接比会漏，所以两边都先去空格。
    w = word.replace(" ", "").replace("\u3000", "")
    n = name.replace(" ", "").replace("\u3000", "")
    if not w:
        return False
    if w in n:
        return True
    for suf in _SUFFIX:
        if w.endswith(suf):
            root = w[: -len(suf)]
            if len(root) >= 2 and root in n:
                return True
    return False


def _score(name: str, strong: list[str], weak: list[str],
           generic_ok: bool = True) -> tuple[int, int]:
    """返回 (强词命中数, 弱词命中数)。

    两者分开存、分开用：排序时强词命中数第一、五方第二、弱词第三。
    弱词不能参与加权打分——「技术」这种词加权后会把「电信技术咨询」
    顶到「软件即服务（SaaS）」前面，而后者才是客户真在做的。

    generic_ok=False 时不认「类目通名」（化妆品/服装/食品…）的命中。
    这类词在本类的几乎每个群都出现，一旦计入，cover 模式的「任一群有强词
    命中即入候选」就会把整类的边缘群全拖进来——3 类的「动物用化妆品」
    「牙膏」「空气芳香剂」就是这么混进建议书的。
    """
    pool_s = strong if generic_ok else [f for f in strong if f not in _GENERIC]
    s = sum(1 for f in pool_s if _word_hit(f, name))
    w = sum(1 for f in weak if _word_hit(f, name))
    return s, w


def _char_hits(name: str, words: list[str]) -> int:
    """单字交集数。词级命中太严时会一项都出不来，单字交集用来认「同域近亲」。

    2026-12-06：客户要求「每类尽量 10 项、与业务有一定关联」，
    而「图画」对「油画 / 年画 / 版画」词级不命中，单字交集能保住这批同域项。
    它只做补位排序依据，不进主排序，避免把「非金属桶」这种字面巧合顶上来。
    """
    pool = set("".join(w for w in words if w))
    return len(set(name) & pool)


def _load_avoid(path) -> dict:
    """载入回避清单：在先商标已核定的具体商品/服务，申报时应避开。

    结构：{"16": {"items": ["图画", "印刷品"], "groups": ["1607"],
                  "marks": [{"name": "金玺印刷", "appno": "7028741"}]}}
    项级优先——同群不同项仍可能一活一死（企权权 4505 实证），
    只有具体项相同才是硬冲突；群级只在项明细缺失时用于降权提示。
    """
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    return {str(k): v for k, v in data.items() if not str(k).startswith("_")}


def _pool(conn, class_no: int, group_no: str,
          strong: list[str], weak: list[str],
          exclude: list[str] | None = None, gname: str = "",
          avoid_items: set[str] | None = None,
          avoid_groups: set[str] | None = None,
          generic_ok: bool = True) -> list[dict]:
    rows = conn.execute(
        "SELECT code, name, group_no, five_party FROM catalog_item "
        "WHERE class_no=? AND group_no=?",
        (class_no, group_no),
    ).fetchall()
    exclude = exclude or []
    avoid_items = avoid_items or set()
    avoid_groups = avoid_groups or set()
    items = []
    for r in rows:
        if any(x and x in r["name"] for x in exclude):
            continue      # 同形不同域：字面命中但对本行业无意义的，直接排除
        s, w = _score(r["name"], strong, weak, generic_ok)
        # 与群名的字面重合：群是业务定位，群内最像群名的项才是该群代表项。
        # 没有这一项时，「为他人推销」（群名）会被「电话市场营销」挤掉。
        ov = len(set(r["name"]) & set(gname)) if gname else 0
        items.append({
            "code": r["code"], "name": r["name"], "group_no": r["group_no"],
            "five_party": bool(r["five_party"]), "weak_hits": w,
            "strong_hits": s, "score": s, "gname_overlap": ov,
            "char_hits": _char_hits(r["name"], strong + weak),
            # 在先商标已核定的项：选了就是正面撞车，必须绕开
            "avoid_hit": r["name"] in avoid_items,
            "group_blocked": group_no in avoid_groups,
        })
    # 相关性（强词命中）→ 非回避项优先 → **与群名的重合比例**（不是重合字数，
    # 否则 22 字的「在虚拟环境中…为他人进行市场营销」靠字数堆出高分，
    # 把 4 字的「市场营销」压到后面，再被近义去重吃掉）
    # → 名字更短更基础 → 同域字面交集 → 五方 → 弱词 → 编码
    items.sort(key=lambda x: (-x["strong_hits"], x["avoid_hit"],
                              -(x["gname_overlap"] / max(len(x["name"]), 1)),
                              len(x["name"]),
                              -x["char_hits"], -x["five_party"],
                              -x["weak_hits"], x["code"] or "~"))
    return items


def _allocate(total: int, order: list[str], pools: dict[str, list[dict]],
              kind: dict[str, str], cover: bool = True,
              caps: dict[str, int] | None = None) -> dict[str, int]:
    """配额分配。两种模式的分歧只在「要不要把名额强行摊到每个群」。

    cover（群是并列品类）：第一轮每群 1 项，余量按群内相关项数加，单群不超 cap。
    focus（群是专业领域）：不强行摊，按相关项数从多到少填满，允许一个群吃掉大部分名额。

    caps 按群给不同上限：核心群 6、其他声明群 2、泛命中群 1。
    2026-12-06：不给 caps 时所有群平权，16 类 1606 拿走 3 项（印刷时刻表、新闻刊物），
    35 类 3501 拿走 3 项（电视广告、广告代理），核心群的唐卡图画反而只有 2 项。
    """
    cap = caps or {}
    quota = {g: 0 for g in order}
    remaining = total
    # 群内可用项数（扣掉回避项，且不超该群上限）。
    # 2026-12-06：旧口径只数「强词命中」的项，而一个群往往只有 1–2 项词级命中，
    # 于是每群最多出 2 项，整类卡在 4–6 项。改为「非回避项总数」后，
    # 同群的字面关联项（油画/年画/版画）能参与补位，10 项才填得满。
    l1 = {g: sum(1 for i in pools.get(g, [])
                 if i["strong_hits"] >= 1 and not i["avoid_hit"]) for g in order}
    qualified = {g: min(cap.get(g, MAX_PER_GROUP),
                        sum(1 for i in pools.get(g, []) if not i["avoid_hit"]))
                 for g in order}

    if cover:
        for g in order:
            if remaining <= 0:
                break
            if not pools.get(g) or qualified[g] <= 0:
                continue
            quota[g] = 1
            remaining -= 1

    while remaining > 0:
        progressed = False
        for g in sorted(order, key=lambda g: (-l1[g], order.index(g))):
            if remaining <= 0:
                break
            if kind.get(g) == "延伸":
                continue
            if quota[g] >= len(pools.get(g, [])):
                continue
            if cover and quota[g] >= cap.get(g, MAX_PER_GROUP):
                continue
            if quota[g] >= max(qualified[g], 1):
                continue
            quota[g] += 1
            remaining -= 1
            progressed = True
        if not progressed:
            break
    return quota


def _take(pool: list[dict], n: int, used: set, fill: bool = False,
          tag: str | None = None) -> list[dict]:
    out = []
    # 近义去重只在**同群内**生效。
    # 2026-12-06：跨群去重时，3502「市场营销研究」先入，把 3503「市场营销」当成
    # 它的子串吃掉——但两者是不同群的不同服务，都该报；结果 3503 只剩下一串
    # 「电话市场营销 / 定向市场营销」变体。
    sib: dict[str, set] = {k[1]: set() for k in used}
    for k in used:
        sib.setdefault(k[1], set()).add(k[0])
    for it in pool:
        if len(out) >= n:
            break
        if it.get("avoid_hit"):
            continue          # 在先商标已核定的项，选了就是正面撞车
        if not fill and tag is None and it["strong_hits"] < 1:
            continue          # 正常取只取词级命中的
        # 补位要过同域闸门：必须与业务/群名有**两个字以上**字面交集，
        # 单字巧合（「印」命中「优惠券（印刷品）」）不算相关。
        if fill and it["strong_hits"] < 1 and it["char_hits"] < 2 and it["gname_overlap"] < 2:
            continue
        # 同群近义重复：已选项若是新项的子串（≥3 字），说明是同一服务的变体。
        # 「电话市场营销」「定向市场营销」都含「市场营销」，报五个不如报一个。
        siblings = sib.setdefault(it["group_no"], set())
        if any(len(nm) >= 3 and (nm in it["name"] or it["name"] in nm)
               for nm in siblings):
            continue
        key = (it["name"], it["group_no"])
        if key in used:
            continue
        used.add(key)
        siblings.add(it["name"])
        out.append({
            "code": it["code"], "name": it["name"], "group_no": it["group_no"],
            "five_party": it["five_party"], "score": it["score"],
            "strong_hits": it["strong_hits"], "char_hits": it.get("char_hits", 0),
            "fill": fill, "kind": tag,
        })
    return out


def assemble(conn, route: dict, per_class: int = 10,
             include_weak: bool = False, avoid: dict | None = None) -> dict:
    classes_out = []
    problems: list[str] = []
    extend_map = _load_extend()
    expand_map = _load_expand()
    mode_map = _load_mode()
    avoid = avoid or {}

    for c in route.get("classes", []):
        # 弱置信度一般是"线索太虚"，跳过。但"问客户"的类不能跳——
        # 客户就是要在报告里看到"如果答是，这套项目就能报"，空壳没法决策。
        if c.get("confidence") == "弱" and not include_weak and c.get("tier") != "问客户":
            continue
        cn = int(c["class_no"])
        raw_strong = c.get("focus") or route.get("focus") or []
        strong, dropped = _clean_focus(conn, cn, raw_strong)
        weak = c.get("focus_weak") or route.get("focus_weak") or []
        strong = _expand(cn, strong, expand_map)
        if dropped:
            problems.append(f"{cn} 类业务词含群名（{'、'.join(dropped)}），已剔除以免整群被拖走")
        if not strong and not weak:
            problems.append(f"{cn} 类缺业务关键词（focus），排序退化到五方优先，结果可能不相关")

        want = [g["group_no"] for g in c.get("groups", [])]
        gmeta = {g["group_no"]: g for g in catalog.get_groups(conn, cn)}
        valid_all = list(gmeta)
        focus_text = "".join(strong) + "".join(weak)
        valid, pruned = [], set()
        for g in valid_all:
            if g in _CLASS_GROUP_EXCLUDE.get(str(cn), set()):
                pruned.add(g)
                problems.append(
                    f"{cn} 类群 {g}（{gmeta[g]['group_name'] or ''}）与本行业无关，整群剔除")
                continue
            gn = gmeta[g]["group_name"] or ""
            if (any(k in gn for k in _MED_GROUP_HINTS)
                    and not any(m in focus_text for m in _MED_FOCUS_HINTS)):
                pruned.add(g)
                problems.append(f"{cn} 类群 {g}（{gn}）属医药领域，与业务无关，已剔除")
                continue
            guarded = False
            for kws, traces in _DOMAIN_GUARDS:
                if any(k in gn for k in kws) and not any(m in focus_text for m in traces):
                    pruned.add(g)
                    problems.append(
                        f"{cn} 类群 {g}（{gn}）属{kws[0]}领域，与业务无关，已剔除")
                    guarded = True
                    break
            if guarded:
                continue
            valid.append(g)
        declared = [g for g in want if g in valid]
        for g in want:
            if g not in valid and g not in pruned:
                problems.append(f"{cn} 类群组 {g} 不存在，已剔除")

        av = avoid.get(str(cn)) or {}
        av_items = {x for x in (av.get("items") or []) if x}
        av_groups = {str(x) for x in (av.get("groups") or []) if x}
        if av_items:
            problems.append(
                f"{cn} 类回避在先项 {len(av_items)} 个（{'、'.join(sorted(av_items)[:8])}），已排除")
        qexc = list(c.get("exclude") or []) + _CLASS_EXCLUDE.get(str(cn), [])
        dec_set = set(declared)
        pools = {g: _pool(conn, cn, g, strong, weak, qexc,
                          gmeta[g]["group_name"] or "", av_items, av_groups,
                          generic_ok=(g in dec_set))
                 for g in valid}

        cover = mode_map.get(str(cn), "focus") == "cover"

        if cover:
            # 群是并列品类：全类扫描，任一群有强词命中即入候选
            hits = [g for g in valid if any(i["strong_hits"] >= 1 for i in pools[g])]
        else:
            # 群是专业领域：只在 route 指定的群里找，不乱铺
            hits = [g for g in declared if any(i["strong_hits"] >= 1 for i in pools[g])]
        # 声明群：route 指定但文字未命中，仍应保留（模型给了 why）
        only_declared = [g for g in declared if g not in hits]
        # 延伸群：同域防御位，只在 cover 模式启用
        ext_pool = [e["group_no"] for e in extend_map.get(str(cn), [])
                    if e["group_no"] in valid and e["group_no"] not in hits
                    and e["group_no"] not in only_declared] if cover else []
        extended = ext_pool[:MAX_EXTEND]

        if not hits and not only_declared and not extended:
            problems.append(f"{cn} 类无任何群组与业务沾边，整类跳过——需人工处理")
            continue

        kind: dict[str, str] = {}
        for g in hits:
            kind[g] = "命中"
        for g in only_declared:
            kind[g] = "声明"
        for g in extended:
            kind[g] = "延伸"

        # 排序：route 声明过的命中群优先，其次其他命中群，再次声明群，最后延伸群。
        # 2026-12-06：「印刷品」这个泛词把 16 类 1605 整群拉成命中群，
        # 补位就从 1605 捞进「优惠券（印刷品）」「聚会用纸制装饰品」；
        # 20 类「装饰品」把 2008 拉进来，出了「食品用塑料装饰品」。分组后不再发生。
        qual = {g: sum(1 for i in pools[g] if i["strong_hits"] >= 1) for g in hits}
        declared_hits = [g for g in hits if g in declared]
        other_hits = [g for g in hits if g not in declared]
        order = (sorted(declared_hits, key=lambda g: (-qual[g], g))
                 + sorted(other_hits, key=lambda g: (-qual[g], g))
                 + only_declared + extended)

        # 名额不够时，先砍延伸群，再砍声明群——覆盖优先但不牺牲业务判断
        while len(order) > per_class:
            if extended:
                extended.pop()
                order.pop()
            elif only_declared:
                only_declared.pop(0)
                order.pop(0)
            else:
                order = order[:per_class]
                break

        # 每群上限：核心群（order 首位）6 项，其他声明群 2 项，泛命中/延伸群 1 项。
        # 名额要跟着业务重心走，不能因为「印刷品」「广告」这类泛词就平分。
        caps = {}
        for idx, g in enumerate(order):
            if idx == 0:
                caps[g] = 6
            elif g in declared:
                caps[g] = 2
            else:
                caps[g] = 1

        quota = _allocate(per_class, order, pools, kind, cover=cover, caps=caps)
        used: set = set()
        items: list[dict] = []
        for g in order:
            n = quota.get(g, 0)
            if n <= 0:
                continue
            # 声明群 / 延伸群允许无词命中（其价值在群覆盖，不在于词）
            tag = None if kind[g] == "命中" else kind[g]
            items += _take(pools[g], n, used, tag=tag)

        # 选不满足：先补未覆盖群，再补同群的字面关联项（同域近亲），
        # 仍然要求过「字面交集」闸门——不跨群乱捞、不按五方硬塞。
        if len(items) < per_class:
            covered_now = {i["group_no"] for i in items}
            leftovers = [it for g in order for it in pools[g]
                         if not it.get("avoid_hit")
                         and (it["name"], it["group_no"]) not in used]
            # 核心群优先，其次声明群，最后未覆盖群——避免为了凑数跳出业务范围
            # 2026-12-06：只按「是否声明群」排时，16 类补位补进 1606 的「印制的地图」，
            # 而 1607 还有一堆图画项没取。
            leftovers.sort(key=lambda x: (x["group_no"] != order[0],
                                          x["group_no"] not in declared,
                                          x["group_no"] in covered_now,
                                          -x["strong_hits"], -x["char_hits"],
                                          -x["gname_overlap"], -x["five_party"],
                                          x["code"] or "~"))
            need = per_class - len(items)
            items += _take(leftovers, need, used, fill=True)
            if len(items) < per_class:
                problems.append(
                    f"{cn} 类可报项目只有 {len(items)} 个（已扣回避项、已过滤字面无关项），"
                    f"不足 {per_class} 项")

        items.sort(key=lambda x: (x.get("fill", False), -x["score"],
                                  -x["five_party"], x["code"] or "~"))
        covered = sorted({i["group_no"] for i in items})
        n_fill = sum(1 for i in items if i["fill"])
        n_ext = sum(1 for i in items if i.get("kind") == "延伸")
        n_decl = sum(1 for i in items if i.get("kind") == "声明")

        if len(covered) < MIN_GROUPS:
            problems.append(
                f"{cn} 类仅覆盖 {len(covered)} 个群组（低于 {MIN_GROUPS} 个下限），"
                f"建议人工从相邻群补 1–2 项")
        if n_fill:
            problems.append(f"{cn} 类有 {n_fill} 项为补位（相关性弱），建议人工替换")
        if n_ext:
            problems.append(f"{cn} 类含 {n_ext} 项同域延伸（防御性占位），可按预算取舍")

        classes_out.append({
            "class_no": cn,
            "confidence": c.get("confidence"),
            "focus": strong,
            "focus_weak": weak,
            "items": items,
            "count": len(items),
            "fill_count": n_fill,
            "extend_count": n_ext,
            "declared_count": n_decl,
            "groups_covered": covered,
            "five_party_count": sum(1 for i in items if i["five_party"]),
        })

    return {"case": route.get("case"), "per_class": per_class,
            "classes": classes_out, "problems": [p for p in problems if p]}


def verify(conn, result: dict) -> dict:
    """逐项复核。issues 是硬错，warnings 是软提示。"""
    issues: list[str] = []
    warnings: list[str] = []
    for c in result["classes"]:
        checked = catalog.validate_names(
            conn, [i["name"] for i in c["items"]], class_no=c["class_no"])
        for v in checked:
            if v["verdict"] == "unknown":
                issues.append(f"{c['class_no']} 类「{v['input']}」不可申报")

        for i in c["items"]:
            code = i.get("code")
            if not code:
                continue
            cn_from_code = int(code[1:3]) if code.startswith("C") else int(code[:2])
            if cn_from_code != c["class_no"]:
                issues.append(f"{code}（{i['name']}）的类号与所在类 {c['class_no']} 不符")

        if len(c["items"]) > result["per_class"]:
            issues.append(f"{c['class_no']} 类超出 {result['per_class']} 项上限")
        if len(c["items"]) < result["per_class"]:
            warnings.append(f"{c['class_no']} 类仅 {len(c['items'])} 项，未满 {result['per_class']}")
        if c.get("fill_count"):
            warnings.append(f"{c['class_no']} 类含 {c['fill_count']} 项补位，需人工替换")
        if len(c["groups_covered"]) < MIN_GROUPS:
            warnings.append(f"{c['class_no']} 类群组覆盖 {len(c['groups_covered'])} 个，"
                            f"建议人工补相邻群")

    return {"ok": not issues, "issues": issues, "warnings": warnings}


def render(result: dict, verify_out: dict) -> str:
    lines = [f"项目清单 · {result['case']}（每类 {result['per_class']} 项）", ""]
    for c in result["classes"]:
        head = (f"## 第 {c['class_no']} 类（{c['confidence']}）"
                f" {c['count']} 项 / 覆盖 {len(c['groups_covered'])} 群"
                f" / 五方 {c['five_party_count']} 项")
        if c.get("extend_count"):
            head += f" / 延伸 {c['extend_count']} 项"
        if c["fill_count"]:
            head += f" / 补位 {c['fill_count']} 项"
        lines.append(head)
        cur = None
        for i in c["items"]:
            if i["group_no"] != cur:
                cur = i["group_no"]
                lines.append(f"  {cur}")
            tags = []
            if i.get("kind"):
                tags.append(i["kind"])
            if i.get("fill"):
                tags.append("补位")
            if not i["five_party"]:
                tags.append("非五方")
            suffix = f"（{'·'.join(tags)}）" if tags else ""
            lines.append(f"    {i['code'] or '——':<9}{i['name']}{suffix}")
        lines.append("")
    if result["problems"]:
        lines.append("调整记录：")
        lines += [f"  · {p}" for p in result["problems"]]
        lines.append("")
    lines.append("复核：" + ("通过" if verify_out["ok"] else "未通过"))
    lines += [f"  ✗ {x}" for x in verify_out.get("issues", [])]
    lines += [f"  ! {x}" for x in verify_out.get("warnings", [])]
    return "\n".join(lines)
