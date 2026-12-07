#!/usr/bin/env python
"""分条 OCR：把页面切成若干横向条带分别识别，解决密集小字被漏检的问题。

背景：整页 1837x2475 直接送 rapidocr，检测器会缩放到固定边长，密集行被合并或丢弃。
实测第 209 页整页只识别出 26 行，而实际约 35 行，整段 3503/3504 内容消失且无报错。

做法：按高度切 4 条，条间留 8% 重叠，逐条识别后按绝对坐标合并，重叠区去重。

用法（用带 rapidocr 的 Python）：
    python scripts/ocr_tiles.py --pdf data/knowledge/ncl-13-2026-full.pdf --pages 235 --strips 4
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image
from rapidocr_onnxruntime import RapidOCR


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--pages", required=True)
    ap.add_argument("--zoom", type=float, default=3.0)
    ap.add_argument("--strips", type=int, default=8)
    ap.add_argument("--cols", type=int, default=1, help="横向列数；>1 会把文字行从中间切断，不建议用")
    ap.add_argument("--overlap", type=float, default=0.35,
                    help="条带重叠比例；必须大于一行字高（约 60px / 2475px ≈ 0.025 的 2 倍以上）")
    ap.add_argument("--configs", default="8:0.35,8:0.15,12:0.25",
                    help="多轮扫描配置 strips:overlap，逗号分隔；各轮结果取并集，比单轮调参可靠")
    ap.add_argument("--out", default="data/pages")
    args = ap.parse_args()

    pages: list[int] = []
    for part in args.pages.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            pages.extend(range(int(a), int(b) + 1))
        else:
            pages.append(int(part))

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    engine = RapidOCR()
    doc = pymupdf.open(args.pdf)

    for p in pages:
        pix = doc[p - 1].get_pixmap(matrix=pymupdf.Matrix(args.zoom, args.zoom), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        W, H = img.size

        configs = [(args.strips, args.overlap)]
        if args.configs:
            configs = []
            for part in args.configs.split(","):
                s, o = part.split(":")
                configs.append((int(s), float(o)))

        merged: list[dict] = []
        for strips, overlap in configs:
            step_y = H / strips
            step_x = W / args.cols
            pad_y = int(step_y * overlap)
            pad_x = int(step_x * overlap)
            for r in range(strips):
                for c in range(args.cols):
                    top = max(0, int(r * step_y) - pad_y)
                    bottom = min(H, int((r + 1) * step_y) + pad_y)
                    left = max(0, int(c * step_x) - pad_x)
                    right = min(W, int((c + 1) * step_x) + pad_x)
                    crop = np.array(img.crop((left, top, right, bottom)))
                    result, _ = engine(crop)
                    for box, text, score in (result or []):
                        xs = [pt[0] + left for pt in box]
                        ys = [pt[1] + top for pt in box]
                        merged.append({
                            "text": text,
                            "score": round(float(score), 4),
                            "box": [round(min(xs), 1), round(min(ys), 1),
                                    round(max(xs), 1), round(max(ys), 1)],
                        })

        # 去重：重叠区会把同一行识别多次，其中可能有被切掉半截字的残片。
        # 同一行且横向重叠时，按「含六位编号 + 文字完整度」保留质量更高的一条。
        merged.sort(key=lambda x: (x["box"][1], x["box"][0]))
        dedup: list[dict] = []
        for it in merged:
            replaced = False
            for idx, prev in enumerate(dedup):
                if abs(prev["box"][1] - it["box"][1]) > 20:
                    continue
                ox = min(prev["box"][2], it["box"][2]) - max(prev["box"][0], it["box"][0])
                span = min(prev["box"][2] - prev["box"][0], it["box"][2] - it["box"][0])
                if span > 0 and ox / span > 0.5:
                    if quality(it["text"]) > quality(prev["text"]):
                        dedup[idx] = it
                    replaced = True
                    break
            if not replaced:
                dedup.append(it)

        dedup.sort(key=lambda x: (round(x["box"][1] / 12), x["box"][0]))
        f = out_dir / f"ocr-tiled-p{p:03d}.json"
        f.write_text(json.dumps({
            "page": p, "zoom": args.zoom, "strips": strips, "cols": args.cols,
            "configs": args.configs,
            "width": W, "height": H, "lines": dedup,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"p{p} -> {f}  ({len(dedup)} lines)")


def quality(text: str) -> tuple:
    """同一行多条候选之间的优劣排序：优先带六位编号，其次文字更长。"""
    codes = len(re.findall(r"[A-Z]?\d{6}", text or ""))
    return (codes, len(text or ""))


if __name__ == "__main__":
    main()
