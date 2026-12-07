"""读缩略图上的文字，判断与本案名称是否构成近似。

为什么要有这一层：商标局检索接口不返回在先商标的名称，只给一张缩略图。
不读图就只能按「同群」猜冲突，而同群不等于名称近似——按实务口径，
名称相同或近似、且商品类似，两个要件同时成立才构成障碍。

输出是判定档位而不是布尔值，因为「完全相同」和「只共用一个字」
在答辩时的处理方式完全不同。
"""
from __future__ import annotations

import re
from pathlib import Path

_ENGINE = None
_CACHE: dict[str, tuple[str, float]] = {}

_NOISE = re.compile(r"[\s·•\.\-—_/\\|®™©（）()\[\]【】,，。;；:：'\"“”‘’]+")


def _engine():
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _ENGINE = RapidOCR()
    return _ENGINE


def norm(s: str) -> str:
    """去掉空格、标点、注册标记，统一全角。"""
    s = (s or "").replace("（", "(").replace("）", ")")
    s = _NOISE.sub("", s)
    return s.upper()


def read(path: str | Path | None) -> tuple[str, float]:
    """识别一张缩略图，返回 (文字, 平均置信度)。读不到返回 ("", 0)。"""
    if not path:
        return "", 0.0
    key = str(path)
    if key in _CACHE:
        return _CACHE[key]
    p = Path(path)
    if not p.exists():
        return "", 0.0
    try:
        res, _ = _engine()(str(p))
    except Exception:                                        # noqa: BLE001
        _CACHE[key] = ("", 0.0)
        return "", 0.0
    if not res:
        _CACHE[key] = ("", 0.0)
        return "", 0.0
    text = "".join(r[1] for r in res)
    conf = sum(float(r[2]) for r in res) / len(res)
    _CACHE[key] = (text, conf)
    return text, conf


def compare(mine: str, theirs: str) -> tuple[str, float]:
    """名称比对，返回 (档位, 近似度 0–1)。

    档位用于报告措辞与是否计为冲突：
      相同 / 字序颠倒 / 包含 / 首字相同 / 仅一字之差 / 不同
    """
    a, b = norm(mine), norm(theirs)
    if not a or not b:
        return "识别不清", 0.0
    if a == b:
        return "相同", 1.0

    # 字序颠倒：字数相同、字符集合相同、顺序不同（筑境 / 境筑）
    if len(a) > 1 and len(a) == len(b) and sorted(a) == sorted(b):
        return "字序颠倒", 0.92

    # 包含：一方是另一方的完整子串（筑境 / 筑境乡墅）
    if len(a) >= 2 and a in b:
        return "被包含", 0.85
    if len(b) >= 2 and b in a:
        return "包含对方", 0.85

    sa, sb = set(a), set(b)
    inter = sa & sb
    # 只差一个字：三字以上，或首字相同（筑境 / 筑镜 这种）
    # 两个字的名字只共用尾字（筑境 / 开境），实务上不判近似，别误伤
    if len(a) == len(b) and len(inter) == len(a) - 1:
        if len(a) >= 3 or a[0] == b[0]:
            return "仅一字之差", 0.7
        return "仅共用单字", 0.3
    # 首字相同、字数相同，共用多数
    if len(a) == len(b) and a[0] == b[0] and len(inter) >= max(2, len(a) - 1):
        return "首字相同", 0.6
    # 共用一个字
    if len(inter) >= 1 and min(len(a), len(b)) <= 3:
        return "仅共用单字", 0.3
    return "不同", 0.1


def is_near(verdict: str) -> bool:
    """是否计入「名称近似」冲突。共用一个字不算，那类不构成障碍。"""
    return verdict in ("相同", "字序颠倒", "被包含", "包含对方",
                       "仅一字之差", "首字相同")


def is_same(verdict: str) -> bool:
    return verdict in ("相同", "字序颠倒")
