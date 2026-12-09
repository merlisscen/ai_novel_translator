"""Rich Markdown-to-DOCX exporter for translated novel chapters."""

from __future__ import annotations

import re

try:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    HAS_DOCX = True
except ImportError:
    HAS_DOCX = False

# Inline formatting tokenizer: ***bold italic***, **bold**, *italic*, `code`
_INLINE_RE = re.compile(
    r"(\*\*\*[^*\n]+?\*\*\*|\*\*[^*\n]+?\*\*|\*[^*\n]+?\*|`[^`\n]+?`)"
)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.*)$")
_BULLET_RE = re.compile(r"^[\*\-]\s+(.*)$")
_HR_RE = re.compile(r"^(?:\*{3,}|-{3,}|_{3,})$")


def _apply_quote_box_style(paragraph) -> None:
    """Add subtle left accent border and light shading to LitRPG/system quote blocks."""
    p_pr = paragraph._p.get_or_add_pPr()

    p_bdr = OxmlElement("w:pBdr")
    left = OxmlElement("w:left")
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), "18")
    left.set(qn("w:space"), "8")
    left.set(qn("w:color"), "4A90E2")
    p_bdr.append(left)
    p_pr.append(p_bdr)

    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), "F3F6FA")
    p_pr.append(shd)


def _add_inline_runs(paragraph, text: str, *, base_bold: bool = False, font_name: str = "Times New Roman") -> None:
    """Append styled runs parsed from Markdown inline formatting."""
    pos = 0
    for m in _INLINE_RE.finditer(text):
        if m.start() > pos:
            run = paragraph.add_run(text[pos : m.start()])
            run.bold = base_bold
            run.font.name = font_name

        token = m.group(0)
        if token.startswith("***") and token.endswith("***") and len(token) > 6:
            run = paragraph.add_run(token[3:-3])
            run.bold = True
            run.italic = True
            run.font.name = font_name
        elif token.startswith("**") and token.endswith("**") and len(token) > 4:
            run = paragraph.add_run(token[2:-2])
            run.bold = True
            run.font.name = font_name
        elif token.startswith("*") and token.endswith("*") and len(token) > 2:
            run = paragraph.add_run(token[1:-1])
            run.bold = base_bold
            run.italic = True
            run.font.name = font_name
        elif token.startswith("`") and token.endswith("`") and len(token) > 2:
            run = paragraph.add_run(token[1:-1])
            run.font.name = "Consolas"
        else:
            run = paragraph.add_run(token)
            run.bold = base_bold
            run.font.name = font_name
        pos = m.end()

    if pos < len(text):
        run = paragraph.add_run(text[pos:])
        run.bold = base_bold
        run.font.name = font_name


def save_markdown_as_docx(
    text: str,
    filepath: str,
    *,
    font_name: str = "Times New Roman",
    font_size_pt: int = 12,
) -> bool:
    """Convert Markdown novel chapter into a cleanly styled DOCX document."""
    if not HAS_DOCX:
        return False

    doc = Document()
    normal_style = doc.styles["Normal"]
    normal_style.font.name = font_name
    normal_style.font.size = Pt(font_size_pt)
    normal_style.paragraph_format.space_after = Pt(6)
    normal_style.paragraph_format.line_spacing = 1.15

    lines = text.splitlines()
    prev_was_empty = True

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            if not prev_was_empty:
                prev_was_empty = True
            continue

        prev_was_empty = False

        # Horizontal divider (scene break)
        if _HR_RE.match(line):
            p = doc.add_paragraph()
            p.alignment = 1  # Center
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(8)
            r = p.add_run("* * *")
            r.font.name = font_name
            r.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            continue

        # Markdown headings (#, ##, ###)
        hm = _HEADING_RE.match(line)
        if hm:
            level = len(hm.group(1))
            content = hm.group(2).strip()
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(12 if level == 1 else 8)
            p.paragraph_format.space_after = Pt(8)
            _add_inline_runs(p, content, base_bold=True, font_name=font_name)
            size_delta = {1: 4, 2: 2, 3: 1}.get(level, 1)
            for run in p.runs:
                run.font.size = Pt(font_size_pt + size_delta)
            continue

        # System / LitRPG quote block (> ...)
        is_quote = line.startswith(">")
        if is_quote:
            inner = re.sub(r"^>+\s*", "", line).strip()
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(20)
            p.paragraph_format.right_indent = Pt(12)
            p.paragraph_format.space_after = Pt(2)
            _apply_quote_box_style(p)

            bm = _BULLET_RE.match(inner)
            if bm:
                r_bullet = p.add_run("• ")
                r_bullet.font.name = font_name
                _add_inline_runs(p, bm.group(1).strip(), font_name=font_name)
            else:
                _add_inline_runs(p, inner, font_name=font_name)
            continue

        # Regular bullet list item
        bm = _BULLET_RE.match(line)
        if bm:
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(18)
            p.paragraph_format.space_after = Pt(3)
            r_bullet = p.add_run("• ")
            r_bullet.font.name = font_name
            _add_inline_runs(p, bm.group(1).strip(), font_name=font_name)
            continue

        # Standard prose / dialogue paragraph
        p = doc.add_paragraph()
        _add_inline_runs(p, line, font_name=font_name)

    doc.save(filepath)
    return True
