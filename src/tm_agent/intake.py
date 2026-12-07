"""intake：把客户的口语原话变成一份可确认的业务画像。

设计原则（三条，改动前先读）：
1. 渠道不是商品。客户说「我做私域社群」，说的是他如何触达客户，不是他卖什么。
   这类词一律从判断文本里剔除，但保留记录——剔除不等于无视。
2. 载体要留痕。App / 小程序 / 网站 可能是自用容器，也可能是为客户开发的服务，
   两种情况差一个 42 类。所以不能删，要转成「载体」字段并触发追问。
3. 不许补全。客户没说怎么收费，就留空并问回去。模型替客户「善解人意」地补一个
   「卖会员」，会直接把类别带偏，而这种错误在下游极难发现。
"""

from __future__ import annotations

import json
from pathlib import Path

from . import config

LEXICON_PATH = config.DATA_DIR / "intake" / "lexicon.json"

_BUCKET_LABEL = {
    "generic": "渠道/口径",
    "third_party": "第三方平台",
    "self_built": "自建载体",
    "offline": "线下场所",
}

# 剔除处留下的标记，让 residue 读起来像一张结构图，而不是被抠烂的残句
_MARK = {
    "generic": "«渠道»",
    "third_party": "«平台»",
    "self_built": "«载体»",
    "offline": "«线下»",
}


def load_lexicon(path: Path | None = None) -> dict:
    p = Path(path) if path else LEXICON_PATH
    return json.loads(p.read_text(encoding="utf-8"))


def strip_channels(text: str, lexicon: dict) -> tuple[str, list[dict]]:
    """从左到右最长匹配，命中即剔除。

    用单次扫描而不是逐个 replace，是为了处理重叠词：
    「直播间」里的「直播」不该被二次命中，「微信群聊」也不该只吃掉「微信群」。
    """
    entries = sorted(lexicon["strip"], key=lambda e: len(e["word"]), reverse=True)
    hits: dict[str, dict] = {}
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        for e in entries:
            w = e["word"]
            if text.startswith(w, i):
                rec = hits.setdefault(w, {
                    "word": w, "bucket": e["bucket"], "why": e["why"], "count": 0,
                })
                rec["count"] += 1
                out.append(_MARK.get(e["bucket"], "«渠道»"))
                i += len(w)
                break
        else:
            out.append(text[i])
            i += 1

    residue = "".join(out)
    residue = " ".join(residue.split())
    return residue, list(hits.values())


def scan_signals(text: str, lexicon: dict) -> tuple[dict[str, list[str]], list[str]]:
    """标记保留在原文里的关键词。只打标签，不做任何类别判断。

    返回 (强信号, 弱信号)。弱信号不参与追问逻辑——像「平台」这种词，
    客户十有八九说的是他入驻的平台，不是他做的平台，直接当技术信号会问错问题。
    """
    strong: dict[str, list[str]] = {}
    weak: list[str] = []
    for e in lexicon["signals"]:
        if e["word"] not in text:
            continue
        if e.get("strength") == "weak":
            weak.append(e["word"])
        else:
            strong.setdefault(e["tag"], []).append(e["word"])
    return strong, weak


def build_assumptions(profile: dict) -> list[dict]:
    """把不确定的地方写成「假设」，而不是「问题」。

    产品约定：不问用户。每条假设必须带上「依据」和「如果不成立会怎样」，
    人扫一眼就能判断这条要不要推翻，比被追问三个问题省事。
    """
    out: list[dict] = []

    if profile["carriers"]:
        words = "、".join(profile["carriers"])
        out.append({
            "assumption": f"{words}按「自己用来交付内容的容器」处理",
            "basis": "客户未说明该载体是否替他人开发",
            "if_wrong": "若是替客户开发或运营，需增加第 42 类（计算机编程与技术服务）",
        })

    if not profile["signals"].get("monetize"):
        out.append({
            "assumption": "收入方式未知，暂不据此增加商业经营类",
            "basis": "原文未出现会员、佣金、广告、收费等词",
            "if_wrong": "若有会员/佣金/广告收入，第 35 类权重会上升为核心",
        })

    if profile["signals"].get("content") and profile["signals"].get("tech"):
        out.append({
            "assumption": "内容与工具两者并存，按「工具为主、内容为辅」处理",
            "basis": "文中同时出现内容词与技术词，未说明主次",
            "if_wrong": "若内容（课程/教程）是主营，第 41 类应升为核心",
        })

    if len(profile["residue"]) < 8:
        out.append({
            "assumption": "业务信息偏少，按最保守解读推进，不额外扩充类别",
            "basis": "剔除渠道词后可判断的内容过短",
            "if_wrong": "补充具体提供物后，类别可能明显增减",
        })

    if profile["platforms"]:
        out.append({
            "assumption": "第三方平台（" + "、".join(profile["platforms"]) + "）仅作渠道，不作类别依据",
            "basis": "入驻平台经营与提供平台服务是两件事",
            "if_wrong": "若客户实为平台方，需重新判断 35/42/38 类",
        })

    return out


def build_profile(text: str, lexicon: dict | None = None) -> dict:
    lex = lexicon or load_lexicon()
    residue, channels = strip_channels(text, lex)
    signals, weak = scan_signals(text, lex)

    bucket_of = {c["word"]: c["bucket"] for c in channels}
    profile = {
        "raw": text,
        "residue": residue,
        "channels": sorted(channels, key=lambda c: -c["count"]),
        "platforms": sorted(w for w, b in bucket_of.items() if b == "third_party"),
        "carriers": sorted(w for w, b in bucket_of.items() if b == "self_built"),
        "offline": any(b == "offline" for b in bucket_of.values()),
        "signals": signals,
        "weak_signals": weak,
        "lexicon_version": lex.get("version"),
    }
    profile["assumptions"] = build_assumptions(profile)
    profile["notes"] = [
        "被剥离的词不参与类别判断，仅作渠道记录；" 
        "若客户主张其中某项就是其服务本身，需人工推翻此结论并说明理由",
    ]
    if profile["platforms"]:
        profile["notes"].append(
            "第三方平台（" + "、".join(profile["platforms"]) + "）不得作为类别依据："
            "入驻平台经营与提供平台服务是两件事")
    return profile


def render(profile: dict) -> str:
    """人话版，给客户/代理人确认用。"""
    lines = ["我这样理解你的业务，请确认或纠正：", ""]
    lines.append(f"  判断依据（已剔除渠道词）  {profile['residue'] or '（无）'}")
    if profile["channels"]:
        lines.append("")
        lines.append("  以下词按渠道处理，不参与类别判断：")
        for c in profile["channels"]:
            label = _BUCKET_LABEL.get(c["bucket"], c["bucket"])
            lines.append(f"    · {c['word']}（{label}，出现 {c['count']} 次）  {c['why']}")
    if profile["signals"]:
        lines.append("")
        lines.append("  识别到的业务信号：")
        for tag, words in profile["signals"].items():
            lines.append(f"    · {tag}: {'、'.join(words)}")
    if profile.get("weak_signals"):
        lines.append(f"    · 弱信号（未用于判断，需人工看）：{'、'.join(profile['weak_signals'])}")
    if profile.get("assumptions"):
        lines.append("")
        lines.append("  以下按默认假设推进（哪条不对，直接说一句即可）：")
        for i, a in enumerate(profile["assumptions"], 1):
            lines.append(f"    {i}. {a['assumption']}")
            lines.append(f"       依据：{a['basis']}")
            lines.append(f"       若不成立：{a['if_wrong']}")
    return "\n".join(lines)
