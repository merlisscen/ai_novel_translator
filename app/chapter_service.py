"""Chapter file management and full prompt assembly."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass

from .config import atomic_write_json, atomic_write_text, load_json_safe
from .docx_exporter import HAS_DOCX, save_markdown_as_docx
from .filter_engine import FilterResult, filter_glossary
from .glossary_manager import flatten_glossary_for_prompt, load_glossary
from .prompt_templates import load_project_meta, render_instruction_template

_CHAPTER_FILE_RE = re.compile(r"^Chapter_(\d+)(?:_raw)?\.(?:txt|docx)$", re.IGNORECASE)


@dataclass
class PromptBuildResult:
    full_prompt: str
    system_part: str
    user_part: str
    filter_result: FilterResult
    context_chars: int


def get_translations_dir(project_dir: str) -> str:
    d = os.path.join(project_dir, "translations")
    os.makedirs(d, exist_ok=True)
    return d


def list_chapter_numbers(project_dir: str) -> list[int]:
    """Return sorted unique chapter numbers existing in translations/."""
    out_dir = get_translations_dir(project_dir)
    nums: set[int] = set()
    try:
        for fname in os.listdir(out_dir):
            m = _CHAPTER_FILE_RE.match(fname)
            if m:
                nums.add(int(m.group(1)))
    except OSError:
        pass
    return sorted(nums)


def get_latest_and_next_chapter(project_dir: str) -> tuple[int, int]:
    nums = list_chapter_numbers(project_dir)
    if not nums:
        return 0, 1
    latest = nums[-1]
    return latest, latest + 1


def delete_chapter_files(project_dir: str, chapter_num: int) -> list[str]:
    """Delete exact files belonging to chapter_num (no substring collision like 1 vs 10)."""
    out_dir = get_translations_dir(project_dir)
    pattern = re.compile(rf"^Chapter_{chapter_num}(?:_raw)?\.(?:txt|docx)$", re.IGNORECASE)
    deleted: list[str] = []
    for fname in os.listdir(out_dir):
        if pattern.match(fname):
            full_path = os.path.join(out_dir, fname)
            os.remove(full_path)
            deleted.append(fname)
    return deleted


def load_previous_chapter_context(
    project_dir: str,
    current_chapter: int,
    context_mode: str = "tail_3000",
) -> str:
    """Load previous chapter translation according to context_mode ('none', 'tail_3000', 'full')."""
    if context_mode == "none" or current_chapter <= 1:
        return ""

    prev_file = os.path.join(
        get_translations_dir(project_dir), f"Chapter_{current_chapter - 1}_raw.txt"
    )
    if not os.path.isfile(prev_file):
        return ""

    try:
        with open(prev_file, "r", encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return ""

    if not text:
        return ""

    if context_mode == "tail_3000" and len(text) > 3000:
        # Cut cleanly on a paragraph or line boundary when possible
        tail = text[-3000:]
        nl = tail.find("\n")
        if 0 < nl < 400:
            tail = tail[nl + 1 :].lstrip()
        return tail

    return text


def ensure_local_instruction(project_dir: str) -> str:
    """Read system_instruction.txt, generating it from project metadata if missing."""
    instr_path = os.path.join(project_dir, "system_instruction.txt")
    if os.path.isfile(instr_path):
        with open(instr_path, "r", encoding="utf-8") as f:
            return f.read()

    meta = load_project_meta(project_dir)
    rendered = render_instruction_template(meta["lang"], meta["genres"], meta["name"])
    atomic_write_text(instr_path, rendered)
    return rendered


def load_story_memory(project_dir: str) -> str:
    """Load optional story_memory.txt containing arc notes / plot summary."""
    mem_path = os.path.join(project_dir, "story_memory.txt")
    if not os.path.isfile(mem_path):
        return ""
    try:
        with open(mem_path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def split_raw_chapter(raw_text: str) -> tuple[str, str]:
    """Split a long raw chapter cleanly into two halves on the nearest paragraph/line break."""
    text = raw_text.strip()
    if len(text) < 20:
        return text, ""
    mid = len(text) // 2

    # Prefer splitting on a double newline near the middle
    best_pos = -1
    best_dist = len(text)
    for m in re.finditer(r"\n\s*\n", text):
        dist = abs(m.start() - mid)
        if dist < best_dist:
            best_dist = dist
            best_pos = m.start()

    if best_pos != -1 and best_dist <= len(text) // 4:
        return text[:best_pos].strip(), text[best_pos:].strip()

    # Fallback: nearest single newline
    for m in re.finditer(r"\n", text):
        dist = abs(m.start() - mid)
        if dist < best_dist:
            best_dist = dist
            best_pos = m.start()

    if best_pos != -1:
        return text[:best_pos].strip(), text[best_pos:].strip()

    return text[:mid].strip(), text[mid:].strip()


def build_translation_prompt(
    project_dir: str,
    raw_text: str,
    chapter_num: int,
    *,
    smart_filter: bool = True,
    enable_condensed: bool = True,
    enable_fuzzy: bool = True,
    enable_partial: bool = True,
    context_mode: str = "tail_3000",
    use_story_memory: bool = True,
    excluded_keys: set[str] | None = None,
) -> PromptBuildResult:
    """Build complete prompt (and separate system/user parts for LLM API)."""
    instruction = ensure_local_instruction(project_dir)

    if use_story_memory:
        memory = load_story_memory(project_dir)
        if memory:
            instruction += f"\n\n### ПАМЯТЬ СЮЖЕТА (ЗАМЕТКИ ПО ТЕКУЩЕЙ АРКЕ):\n{memory}\n"

    context_text = load_previous_chapter_context(project_dir, chapter_num, context_mode)
    if context_text:
        label = (
            "КОНТЕКСТ (КОНЦОВКА ПРЕДЫДУЩЕЙ ГЛАВЫ)"
            if context_mode == "tail_3000"
            else "КОНТЕКСТ (ПРЕДЫДУЩАЯ ГЛАВА ЦЕЛИКОМ)"
        )
        instruction += f"\n\n### {label}:\n{context_text}\n"

    full_glossary = load_glossary(project_dir)
    flt = filter_glossary(
        raw_text,
        full_glossary,
        smart_filter=smart_filter,
        enable_condensed=enable_condensed,
        enable_fuzzy=enable_fuzzy,
        enable_partial=enable_partial,
    )

    filtered_dict = flt.filtered_glossary
    if excluded_keys:
        filtered_dict = {
            cat: {k: v for k, v in terms.items() if k not in excluded_keys}
            for cat, terms in filtered_dict.items()
        }
        filtered_dict = {cat: t for cat, t in filtered_dict.items() if t}

    ai_glossary = flatten_glossary_for_prompt(filtered_dict)
    gloss_str = "```json\n" + json.dumps(ai_glossary, ensure_ascii=False, indent=2) + "\n```"

    if "{GLOSSARY_PLACEHOLDER}" in instruction:
        system_part = instruction.replace("{GLOSSARY_PLACEHOLDER}", gloss_str)
    elif "{{GLOSSARY_PLACEHOLDER}}" in instruction:
        system_part = instruction.replace("{{GLOSSARY_PLACEHOLDER}}", gloss_str)
    else:
        system_part = f"{instruction}\n\nGLOSSARY:\n{gloss_str}"

    user_part = f"### ИСХОДНЫЙ ТЕКСТ:\n\n{raw_text.strip()}"
    full_prompt = f"{user_part}\n\n---\n\n{system_part}"

    return PromptBuildResult(
        full_prompt=full_prompt,
        system_part=system_part,
        user_part=user_part,
        filter_result=flt,
        context_chars=len(context_text),
    )


def save_translated_chapter(project_dir: str, chapter_label: str, text: str) -> tuple[str, str]:
    """Save raw Markdown text and DOCX (or fallback .txt) for a chapter. Returns (raw_path, out_path)."""
    out_dir = get_translations_dir(project_dir)
    raw_path = os.path.join(out_dir, f"Chapter_{chapter_label}_raw.txt")
    atomic_write_text(raw_path, text)

    if HAS_DOCX:
        docx_path = os.path.join(out_dir, f"Chapter_{chapter_label}.docx")
        save_markdown_as_docx(text, docx_path)
        return raw_path, docx_path

    txt_path = os.path.join(out_dir, f"Chapter_{chapter_label}.txt")
    shutil.copy2(raw_path, txt_path)
    return raw_path, txt_path


# --- GLOBAL SEARCH ACROSS TRANSLATED CHAPTERS ---

@dataclass
class ChapterSearchMatch:
    chapter_num: int
    line_num: int
    snippet: str
    filepath: str


def search_across_chapters(
    project_dir: str,
    query: str,
    *,
    case_sensitive: bool = False,
    use_regex: bool = False,
    max_results: int = 500,
) -> list[ChapterSearchMatch]:
    """Search for text or regex across all translated chapters of a project."""
    q = query.strip()
    if not q:
        return []

    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = re.compile(q if use_regex else re.escape(q), flags)
    out_dir = get_translations_dir(project_dir)
    matches: list[ChapterSearchMatch] = []

    for num in list_chapter_numbers(project_dir):
        fpath = os.path.join(out_dir, f"Chapter_{num}_raw.txt")
        if not os.path.isfile(fpath):
            fpath = os.path.join(out_dir, f"Chapter_{num}.txt")
        if not os.path.isfile(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                for lno, line in enumerate(f, start=1):
                    m = pattern.search(line)
                    if not m:
                        continue
                    s = max(0, m.start() - 45)
                    e = min(len(line), m.end() + 55)
                    snip = line[s:e].strip()
                    if s > 0:
                        snip = "…" + snip
                    if e < len(line):
                        snip = snip + "…"
                    matches.append(ChapterSearchMatch(num, lno, snip, fpath))
                    if len(matches) >= max_results:
                        return matches
        except OSError:
            continue
    return matches


# --- DRAFT AUTO-SAVE / RESTORE ---

def save_draft(project_dir: str, raw_text: str, response_text: str, chapter_str: str) -> None:
    """Persist unsaved RAW/response work in project's draft.json."""
    draft_path = os.path.join(project_dir, "draft.json")
    if not raw_text.strip() and not response_text.strip():
        clear_draft(project_dir)
        return
    atomic_write_json(
        draft_path,
        {"raw": raw_text, "response": response_text, "chapter": chapter_str},
        indent=2,
    )


def load_draft(project_dir: str) -> dict[str, str] | None:
    data = load_json_safe(os.path.join(project_dir, "draft.json"))
    if isinstance(data, dict) and (data.get("raw") or data.get("response")):
        return {
            "raw": str(data.get("raw", "")),
            "response": str(data.get("response", "")),
            "chapter": str(data.get("chapter", "")),
        }
    return None


def clear_draft(project_dir: str) -> None:
    draft_path = os.path.join(project_dir, "draft.json")
    try:
        if os.path.isfile(draft_path):
            os.remove(draft_path)
    except OSError:
        pass


# --- BATCH CHAPTER QUEUE HELPERS ---

@dataclass
class QueueItem:
    label: str
    raw_text: str
    source_path: str = ""
    status: str = "Ожидает"  # "Ожидает", "В работе", "Готово", "Ошибка"


def _natural_sort_key(text: str) -> list[int | str]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def load_queue_from_files(filepaths: list[str]) -> list[QueueItem]:
    """Load multiple .txt chapter files in natural numeric order (ch1, ch2, ..., ch10)."""
    ordered = sorted(filepaths, key=lambda p: _natural_sort_key(os.path.basename(p)))
    items: list[QueueItem] = []
    for path in ordered:
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                content = f.read().strip()
            if content:
                items.append(QueueItem(label=os.path.basename(path), raw_text=content, source_path=path))
        except OSError:
            continue
    return items


# Detects chapter headings in Korean, Chinese, Japanese, English, Russian, or explicit dividers
_BOOK_SPLIT_RE = re.compile(
    r"(?m)^[ \t]*(?:"
    r"(?:Chapter|Ch\.?|Episode|Ep\.?|Глава|Часть)\s*\d+[^\n]*"
    r"|제?\s*\d+\s*(?:화|장|편|회)[^\n]*"
    r"|第\s*[\d一二三四五六七八九十百千万]+\s*[章話回节節][^\n]*"
    r"|={5,}|#{3,}\s*Chapter[^\n]*"
    r")$"
    ,
    re.IGNORECASE,
)


def split_book_text_into_chapters(full_text: str) -> list[QueueItem]:
    """Split a single multi-chapter raw .txt file into individual QueueItem chapters."""
    text = full_text.strip()
    if not text:
        return []

    matches = list(_BOOK_SPLIT_RE.finditer(text))
    if len(matches) < 2:
        return [QueueItem(label="Глава 1 (весь файл)", raw_text=text)]

    items: list[QueueItem] = []
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        chunk = text[start:end].strip()
        if not chunk:
            continue
        heading = m.group(0).strip()
        if re.match(r"^={5,}$", heading):
            # Drop divider line and use first real line as label
            lines = chunk.splitlines()[1:]
            chunk = "\n".join(lines).strip()
            heading = (lines[0].strip()[:60] if lines else f"Глава {len(items) + 1}")
        if chunk:
            items.append(QueueItem(label=heading[:65], raw_text=chunk))
    return items

