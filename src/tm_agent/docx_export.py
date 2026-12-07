"""把建议书 Markdown 转成客户能直接看的 Word。

只处理 report.py 实际会产出的语法子集：标题、段落、表格、引用、无序列表、
加粗/斜体、行内代码。不做完整 Markdown 兼容——那是过度设计。
"""
from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Cm

BODY_FONT = "宋体"
HEAD_FONT = "微软雅黑"
BODY_SIZE = Pt(10.5)


def _set_cn_font(run, name: str) -> None:
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name)


_INLINE = re.compile(r"(\*\*.+?\*\*|__.+?__|`.+?`|(?<!\*)\*(?!\*).+?(?<!\*)\*(?!\*))")


def _add_inline(par, text: str, base_size: Pt | None = None) -> None:
    """把 **粗** / *斜* / `码` 拆成 run，其余原样。"""
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            r = par.add_run(text[pos:m.start()])
            _set_cn_font(r, BODY_FONT)
            if base_size:
                r.font.size = base_size
        tok = m.group(0)
        if tok.startswith("**") or tok.startswith("__"):
            r = par.add_run(tok[2:-2])
            r.bold = True
        elif tok.startswith("`"):
            r = par.add_run(tok[1:-1])
            _set_cn_font(r, "Consolas")
            r.font.size = Pt(9.5)
            r.font.color.rgb = RGBColor(0x44, 0x44, 0x44)
            pos = m.end()
            continue
        else:
            r = par.add_run(tok[1:-1])
            r.italic = True
        _set_cn_font(r, BODY_FONT)
        if base_size:
            r.font.size = base_size
        pos = m.end()
    if pos < len(text):
        r = par.add_run(text[pos:])
        _set_cn_font(r, BODY_FONT)
        if base_size:
            r.font.size = base_size


def _shade(cell, hexcolor: str) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    shd = tcpr.makeelement(qn("w:shd"), {})
    shd.set(qn("w:fill"), hexcolor)
    tcpr.append(shd)


def _add_table(doc: Document, rows: list[str]) -> None:
    grid = []
    for line in rows:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue                      # 分隔行 |---|
        grid.append(cells)
    if not grid:
        return
    ncol = max(len(r) for r in grid)
    t = doc.add_table(rows=0, cols=ncol)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, cells in enumerate(grid):
        cells = cells + [""] * (ncol - len(cells))
        row = t.add_row()
        for j, txt in enumerate(cells):
            cell = row.cells[j]
            cell.text = ""
            par = cell.paragraphs[0]
            par.paragraph_format.space_before = Pt(2)
            par.paragraph_format.space_after = Pt(2)

            # 单元格里是图片引用就插图，插不了退化成破折号
            mpic = re.fullmatch(r"!\[[^\]]*\]\(([^)]+)\)", txt)
            if mpic:
                src = Path(mpic.group(1))
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                if src.exists():
                    try:
                        par.add_run().add_picture(str(src), width=Cm(1.5))
                    except Exception:                          # noqa: BLE001
                        _add_inline(par, "见图", Pt(9))
                else:
                    _add_inline(par, "—", Pt(9))
                if i == 0:
                    for r in par.runs:
                        r.bold = True
                    _shade(cell, "EDF2F9")
                continue

            _add_inline(par, txt, Pt(9.5) if i else Pt(9.5))
            if i == 0:
                for r in par.runs:
                    r.bold = True
                _shade(cell, "EDF2F9")
    doc.add_paragraph()


def md_to_docx(md: str, out_path: Path, title: str | None = None) -> Path:
    doc = Document()

    # 页边距与默认字体
    for sec in doc.sections:
        sec.top_margin = Cm(2.2)
        sec.bottom_margin = Cm(2.2)
        sec.left_margin = Cm(2.4)
        sec.right_margin = Cm(2.4)
    style = doc.styles["Normal"]
    style.font.name = BODY_FONT
    style.font.size = BODY_SIZE
    style.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    style.paragraph_format.line_spacing = 1.35
    style.paragraph_format.space_after = Pt(4)

    lines = md.splitlines()
    i = 0
    buf: list[str] = []

    def flush():
        nonlocal buf
        if buf:
            _add_table(doc, buf)
            buf = []

    while i < len(lines):
        raw = lines[i]
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("|"):
            buf.append(stripped)
            i += 1
            continue
        flush()

        if not stripped:
            i += 1
            continue

        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            lvl = len(m.group(1))
            txt = m.group(2).strip()
            if lvl == 1:
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_before = Pt(6)
                p.paragraph_format.space_after = Pt(14)
                _add_inline(p, txt, Pt(19))
                for r in p.runs:
                    r.bold = True
                    _set_cn_font(r, HEAD_FONT)
            elif lvl == 2:
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(14)
                p.paragraph_format.space_after = Pt(6)
                _add_inline(p, txt, Pt(14))
                for r in p.runs:
                    r.bold = True
                    _set_cn_font(r, HEAD_FONT)
            else:
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(9)
                p.paragraph_format.space_after = Pt(4)
                _add_inline(p, txt, Pt(11.5))
                for r in p.runs:
                    r.bold = True
                    _set_cn_font(r, HEAD_FONT)
            i += 1
            continue

        # 引用块（报告的注释、口径说明），缩进 + 灰字
        if stripped.startswith(">"):
            txt = stripped.lstrip(">").strip()
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.5)
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(6)
            _add_inline(p, txt, Pt(9.5))
            for r in p.runs:
                r.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
            i += 1
            continue

        # 无序列表，含两级缩进
        m = re.match(r"^(\s*)[-*]\s+(.*)$", raw)
        if m:
            depth = len(m.group(1)) // 2
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.6 + 0.55 * depth)
            p.paragraph_format.first_line_indent = Cm(-0.35)
            p.paragraph_format.space_after = Pt(2)
            bullet = "·" if depth == 0 else "-"
            r = p.add_run(f"{bullet} ")
            _set_cn_font(r, BODY_FONT)
            _add_inline(p, m.group(2).strip(), BODY_SIZE)
            i += 1
            continue

        # 有序列表
        m = re.match(r"^\s*(\d+)[.)]\s+(.*)$", raw)
        if m:
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.6)
            p.paragraph_format.first_line_indent = Cm(-0.45)
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(f"{m.group(1)}. ")
            _set_cn_font(r, BODY_FONT)
            _add_inline(p, m.group(2).strip(), BODY_SIZE)
            i += 1
            continue

        # 普通段落
        p = doc.add_paragraph()
        _add_inline(p, stripped, BODY_SIZE)
        i += 1

    flush()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path
