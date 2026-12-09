"""Compile multiple translated chapters into a single DOCX, EPUB 3, FB2 (FictionBook 2.0), or TXT book."""

from __future__ import annotations

import html
import os
import re
import zipfile
from datetime import date, datetime, timezone


def _random_uuid4() -> str:
    """Generate RFC-4122 UUIDv4 using os.urandom (avoids `uuid` import for v14 EXE compatibility)."""
    b = bytearray(os.urandom(16))
    b[6] = (b[6] & 0x0F) | 0x40
    b[8] = (b[8] & 0x3F) | 0x80
    h = b.hex()
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"

from .chapter_service import get_translations_dir, list_chapter_numbers
from .docx_exporter import HAS_DOCX, _BULLET_RE, _HEADING_RE, _HR_RE, _add_inline_runs, _apply_quote_box_style

if HAS_DOCX:
    from docx import Document
    from docx.shared import Pt, RGBColor


def _load_chapters(project_dir: str, start_chap: int, end_chap: int) -> list[tuple[int, str, str]]:
    """Return list of (chapter_num, title, body_text) for chapters in [start_chap, end_chap]."""
    out_dir = get_translations_dir(project_dir)
    nums = [n for n in list_chapter_numbers(project_dir) if start_chap <= n <= end_chap]
    chapters: list[tuple[int, str, str]] = []

    for num in nums:
        raw_path = os.path.join(out_dir, f"Chapter_{num}_raw.txt")
        if not os.path.isfile(raw_path):
            raw_path = os.path.join(out_dir, f"Chapter_{num}.txt")
        if not os.path.isfile(raw_path):
            continue
        with open(raw_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            continue

        lines = content.splitlines()
        first = lines[0].strip()
        # Use first line as chapter heading if it looks like a heading/title
        if len(first) <= 120 and (
            first.startswith("#") or re.match(r"^(?:глава|chapter|пролог|эпилог|часть)\b", first, re.IGNORECASE)
        ):
            title = re.sub(r"^#+\s*", "", first).strip()
            body = "\n".join(lines[1:]).strip()
        else:
            title = f"Глава {num}"
            body = content
        chapters.append((num, title, body))
    return chapters


def export_book_txt(
    project_dir: str,
    out_path: str,
    *,
    book_title: str,
    author: str = "",
    start_chap: int = 1,
    end_chap: int = 999999,
) -> int:
    chapters = _load_chapters(project_dir, start_chap, end_chap)
    if not chapters:
        raise ValueError("В выбранном диапазоне нет глав для сборки.")

    parts: list[str] = [book_title]
    if author:
        parts.append(f"Автор: {author}")
    parts.append("=" * 60 + "\n")

    for _num, title, body in chapters:
        parts.append(f"\n{title}\n{'-' * len(title)}\n\n{body}\n")

    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(parts))
    return len(chapters)


def export_book_docx(
    project_dir: str,
    out_path: str,
    *,
    book_title: str,
    author: str = "",
    start_chap: int = 1,
    end_chap: int = 999999,
    font_name: str = "Times New Roman",
    font_size_pt: int = 12,
) -> int:
    if not HAS_DOCX:
        raise RuntimeError("Библиотека python-docx не установлена.")

    chapters = _load_chapters(project_dir, start_chap, end_chap)
    if not chapters:
        raise ValueError("В выбранном диапазоне нет глав для сборки.")

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = font_name
    normal.font.size = Pt(font_size_pt)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.15

    # Title page
    p_title = doc.add_paragraph()
    p_title.alignment = 1
    p_title.paragraph_format.space_before = Pt(120)
    r_t = p_title.add_run(book_title)
    r_t.bold = True
    r_t.font.name = font_name
    r_t.font.size = Pt(24)

    if author:
        p_auth = doc.add_paragraph()
        p_auth.alignment = 1
        p_auth.paragraph_format.space_before = Pt(12)
        r_a = p_auth.add_run(author)
        r_a.italic = True
        r_a.font.name = font_name
        r_a.font.size = Pt(14)

    p_range = doc.add_paragraph()
    p_range.alignment = 1
    p_range.paragraph_format.space_before = Pt(18)
    r_r = p_range.add_run(f"Главы {chapters[0][0]}–{chapters[-1][0]}  ({len(chapters)} шт.)")
    r_r.font.name = font_name
    r_r.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    for _num, title, body in chapters:
        doc.add_page_break()
        h = doc.add_heading(title, level=1)
        for run in h.runs:
            run.font.name = font_name

        for raw_line in body.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if _HR_RE.match(line):
                p = doc.add_paragraph()
                p.alignment = 1
                r = p.add_run("* * *")
                r.font.name = font_name
                r.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
                continue
            hm = _HEADING_RE.match(line)
            if hm:
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(8)
                _add_inline_runs(p, hm.group(2).strip(), base_bold=True, font_name=font_name)
                continue
            if line.startswith(">"):
                inner = re.sub(r"^>+\s*", "", line).strip()
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Pt(20)
                p.paragraph_format.right_indent = Pt(12)
                p.paragraph_format.space_after = Pt(2)
                _apply_quote_box_style(p)
                bm = _BULLET_RE.match(inner)
                if bm:
                    p.add_run("• ").font.name = font_name
                    _add_inline_runs(p, bm.group(1).strip(), font_name=font_name)
                else:
                    _add_inline_runs(p, inner, font_name=font_name)
                continue
            bm = _BULLET_RE.match(line)
            if bm:
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Pt(18)
                p.add_run("• ").font.name = font_name
                _add_inline_runs(p, bm.group(1).strip(), font_name=font_name)
                continue
            p = doc.add_paragraph()
            _add_inline_runs(p, line, font_name=font_name)

    doc.save(out_path)
    return len(chapters)


def _md_inline_to_fb2(text: str) -> str:
    """Convert inline Markdown (**bold**, *italic*) safely into escaped FB2 XML."""
    escaped = html.escape(text, quote=False)
    # ***bold italic***
    escaped = re.sub(
        r"\*\*\*([^*\n]+?)\*\*\*", r"<strong><emphasis>\1</emphasis></strong>", escaped
    )
    # **bold**
    escaped = re.sub(r"\*\*([^*\n]+?)\*\*", r"<strong>\1</strong>", escaped)
    # *italic*
    escaped = re.sub(r"\*([^*\n]+?)\*", r"<emphasis>\1</emphasis>", escaped)
    return escaped


def export_book_fb2(
    project_dir: str,
    out_path: str,
    *,
    book_title: str,
    author: str = "",
    start_chap: int = 1,
    end_chap: int = 999999,
) -> int:
    """Export chapters as a valid FictionBook 2.0 (.fb2) ebook with chapter sections."""
    chapters = _load_chapters(project_dir, start_chap, end_chap)
    if not chapters:
        raise ValueError("В выбранном диапазоне нет глав для сборки.")

    safe_title = html.escape(book_title, quote=False)
    safe_author = html.escape(author or "Unknown", quote=False)
    today_iso = date.today().isoformat()

    sections: list[str] = []
    for _num, title, body in chapters:
        sec_lines = [
            "    <section>",
            f"      <title><p>{html.escape(title, quote=False)}</p></title>",
        ]
        in_cite = False
        for raw_line in body.splitlines():
            line = raw_line.strip()
            if not line:
                if in_cite:
                    sec_lines.append("      </cite>")
                    in_cite = False
                continue

            if line.startswith(">"):
                if not in_cite:
                    sec_lines.append("      <cite>")
                    in_cite = True
                inner = re.sub(r"^>+\s*", "", line).strip()
                bm = _BULLET_RE.match(inner)
                if bm:
                    inner = "• " + bm.group(1).strip()
                sec_lines.append(f"        <p>{_md_inline_to_fb2(inner)}</p>")
                continue

            if in_cite:
                sec_lines.append("      </cite>")
                in_cite = False

            if _HR_RE.match(line):
                sec_lines.append("      <empty-line/>")
                sec_lines.append("      <subtitle>* * *</subtitle>")
                sec_lines.append("      <empty-line/>")
                continue

            hm = _HEADING_RE.match(line)
            if hm:
                sec_lines.append(f"      <subtitle>{_md_inline_to_fb2(hm.group(2).strip())}</subtitle>")
                continue

            bm = _BULLET_RE.match(line)
            if bm:
                sec_lines.append(f"      <p>• {_md_inline_to_fb2(bm.group(1).strip())}</p>")
                continue

            sec_lines.append(f"      <p>{_md_inline_to_fb2(line)}</p>")

        if in_cite:
            sec_lines.append("      </cite>")
        sec_lines.append("    </section>")
        sections.append("\n".join(sec_lines))

    fb2_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
  <description>
    <title-info>
      <genre>sf_fantasy</genre>
      <author><nickname>{safe_author}</nickname></author>
      <book-title>{safe_title}</book-title>
      <lang>ru</lang>
    </title-info>
    <document-info>
      <author><nickname>AI Novel Translator</nickname></author>
      <program-used>AI Novel Translator v15.1</program-used>
      <date>{today_iso}</date>
      <version>1.0</version>
    </document-info>
  </description>
  <body>
    <title><p>{safe_title}</p></title>
{chr(10).join(sections)}
  </body>
</FictionBook>
"""
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(fb2_xml)
    return len(chapters)


def _md_inline_to_xhtml(text: str) -> str:
    escaped = html.escape(text, quote=False)
    escaped = re.sub(r"\*\*\*([^*\n]+?)\*\*\*", r"<strong><em>\1</em></strong>", escaped)
    escaped = re.sub(r"\*\*([^*\n]+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"\*([^*\n]+?)\*", r"<em>\1</em>", escaped)
    return escaped


def _chapter_to_xhtml(title: str, body: str) -> str:
    parts: list[str] = [f"  <h1>{html.escape(title, quote=False)}</h1>"]
    in_quote = False

    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            if in_quote:
                parts.append("  </blockquote>")
                in_quote = False
            continue

        if line.startswith(">"):
            if not in_quote:
                parts.append('  <blockquote class="sysbox">')
                in_quote = True
            inner = re.sub(r"^>+\s*", "", line).strip()
            bm = _BULLET_RE.match(inner)
            if bm:
                inner = "• " + bm.group(1).strip()
            parts.append(f"    <p>{_md_inline_to_xhtml(inner)}</p>")
            continue

        if in_quote:
            parts.append("  </blockquote>")
            in_quote = False

        if _HR_RE.match(line):
            parts.append('  <p class="scene-break">* * *</p>')
            continue

        hm = _HEADING_RE.match(line)
        if hm:
            parts.append(f"  <h2>{_md_inline_to_xhtml(hm.group(2).strip())}</h2>")
            continue

        bm = _BULLET_RE.match(line)
        if bm:
            parts.append(f'  <p class="bullet">• {_md_inline_to_xhtml(bm.group(1).strip())}</p>')
            continue

        parts.append(f"  <p>{_md_inline_to_xhtml(line)}</p>")

    if in_quote:
        parts.append("  </blockquote>")

    body_html = "\n".join(parts)
    safe_t = html.escape(title, quote=False)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="ru" lang="ru">
<head>
  <meta charset="utf-8"/>
  <title>{safe_t}</title>
  <link rel="stylesheet" type="text/css" href="style.css"/>
</head>
<body>
{body_html}
</body>
</html>
"""


def export_book_epub(
    project_dir: str,
    out_path: str,
    *,
    book_title: str,
    author: str = "",
    start_chap: int = 1,
    end_chap: int = 999999,
) -> int:
    """Compile chapters into a standards-compliant EPUB 3 (+ NCX) ebook using pure stdlib."""
    chapters = _load_chapters(project_dir, start_chap, end_chap)
    if not chapters:
        raise ValueError("В выбранном диапазоне нет глав для сборки.")

    book_id = f"urn:uuid:{_random_uuid4()}"
    safe_title = html.escape(book_title, quote=False)
    safe_author = html.escape(author or "Unknown", quote=False)
    modified_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    style_css = """body { font-family: Georgia, serif; line-height: 1.5; margin: 1em; }
h1 { text-align: center; font-size: 1.45em; margin: 1.2em 0 1em 0; }
h2 { font-size: 1.15em; margin: 1em 0 0.5em 0; }
p { text-indent: 1.2em; margin: 0.35em 0; }
p.scene-break { text-indent: 0; text-align: center; margin: 1em 0; color: #666; }
p.bullet { text-indent: 0; padding-left: 1em; }
blockquote.sysbox {
  margin: 0.8em 0.5em;
  padding: 0.6em 0.9em;
  border-left: 3px solid #4a90e2;
  background-color: #f3f6fa;
}
blockquote.sysbox p { text-indent: 0; margin: 0.2em 0; }
"""

    container_xml = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

    manifest_items = [
        '    <item id="css" href="style.css" media-type="text/css"/>',
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
    ]
    spine_items: list[str] = []
    nav_links: list[str] = []
    ncx_points: list[str] = []
    chapter_files: list[tuple[str, str]] = []

    for idx, (_num, title, body) in enumerate(chapters, start=1):
        fname = f"ch_{idx:04d}.xhtml"
        item_id = f"ch{idx:04d}"
        manifest_items.append(f'    <item id="{item_id}" href="{fname}" media-type="application/xhtml+xml"/>')
        spine_items.append(f'    <itemref idref="{item_id}"/>')
        esc_t = html.escape(title, quote=False)
        nav_links.append(f'      <li><a href="{fname}">{esc_t}</a></li>')
        ncx_points.append(
            f'    <navPoint id="np-{idx}" playOrder="{idx}">'
            f'<navLabel><text>{esc_t}</text></navLabel>'
            f'<content src="{fname}"/></navPoint>'
        )
        chapter_files.append((fname, _chapter_to_xhtml(title, body)))

    content_opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="BookId" xml:lang="ru">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="BookId">{book_id}</dc:identifier>
    <dc:title>{safe_title}</dc:title>
    <dc:creator>{safe_author}</dc:creator>
    <dc:language>ru</dc:language>
    <meta property="dcterms:modified">{modified_iso}</meta>
  </metadata>
  <manifest>
{chr(10).join(manifest_items)}
  </manifest>
  <spine toc="ncx">
{chr(10).join(spine_items)}
  </spine>
</package>
"""

    nav_xhtml = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ru" lang="ru">
<head>
  <meta charset="utf-8"/>
  <title>Оглавление</title>
  <link rel="stylesheet" type="text/css" href="style.css"/>
</head>
<body>
  <nav epub:type="toc" id="toc">
    <h1>{safe_title}</h1>
    <ol>
{chr(10).join(nav_links)}
    </ol>
  </nav>
</body>
</html>
"""

    toc_ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head>
    <meta name="dtb:uid" content="{book_id}"/>
  </head>
  <docTitle><text>{safe_title}</text></docTitle>
  <navMap>
{chr(10).join(ncx_points)}
  </navMap>
</ncx>
"""

    with zipfile.ZipFile(out_path, "w") as zf:
        # EPUB spec: mimetype MUST be first and stored uncompressed
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", style_css, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", content_opf, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", toc_ncx, compress_type=zipfile.ZIP_DEFLATED)
        for fname, xhtml in chapter_files:
            zf.writestr(f"OEBPS/{fname}", xhtml, compress_type=zipfile.ZIP_DEFLATED)

    return len(chapters)

