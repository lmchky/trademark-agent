#!/usr/bin/env python
"""OCR 探针 / 产出器（构建期工具，不进入项目运行时依赖）。

本机 Python 3.15 装不了 onnxruntime，因此用能跑 rapidocr 的 Python 执行。
输出 JSON：{page, zoom, lines:[{text, score, box}]}

用法（用带 rapidocr 的 Python）：
    python scripts/ocr_dump.py --pdf "E:/L/Downloads/尼斯分类.pdf" --pages 234 --zoom 3
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pymupdf
from rapidocr_onnxruntime import RapidOCR


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--pages", required=True, help="如 234 或 234-236")
    ap.add_argument("--zoom", type=float, default=3.0)
    ap.add_argument("--out", default="data/pages")
    ap.add_argument("--img-dir", default="data/pages")
    args = ap.parse_args()

    out_dir = Path(args.out)
    img_dir = Path(args.img_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    img_dir.mkdir(parents=True, exist_ok=True)

    pages: list[int] = []
    for part in args.pages.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            pages.extend(range(int(a), int(b) + 1))
        else:
            pages.append(int(part))

    engine = RapidOCR()
    doc = pymupdf.open(args.pdf)

    for p in pages:
        if not 1 <= p <= doc.page_count:
            print(f"skip p{p}: out of range")
            continue
        pix = doc[p - 1].get_pixmap(matrix=pymupdf.Matrix(args.zoom, args.zoom), alpha=False)
        img = img_dir / f"p{p:03d}.png"
        pix.save(img)

        result, _ = engine(str(img))
        lines = []
        for box, text, score in (result or []):
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            lines.append({
                "text": text,
                "score": round(float(score), 4),
                "box": [round(min(xs), 1), round(min(ys), 1),
                        round(max(xs), 1), round(max(ys), 1)],
            })
        lines.sort(key=lambda x: (round(x["box"][1] / 12), x["box"][0]))

        f = out_dir / f"ocr-p{p:03d}.json"
        f.write_text(json.dumps({
            "page": p, "zoom": args.zoom,
            "width": pix.width, "height": pix.height,
            "lines": lines,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"p{p} -> {f}  ({len(lines)} lines, {pix.width}x{pix.height})")


if __name__ == "__main__":
    main()
