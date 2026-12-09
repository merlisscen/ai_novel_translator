"""Glossary storage (gender + notes + aliases + mtime cache), AI parsing, QA + Auto-fix, consistency check, diffing, backups, CSV I/O."""

from __future__ import annotations

import copy
import csv
import glob
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .config import (
    CATEGORY_MAP,
    GENDER_PROMPT_MAP,
    GENDER_TAG_MAP,
    atomic_write_json,
    load_json_safe,
)

MAX_BACKUPS = 50

# In-memory cache keyed by normalized glossary path -> (mtime_ns, size, data)
_GLOSSARY_CACHE: dict[str, tuple[int, int, dict[str, dict[str, Any]]]] = {}


def empty_glossary() -> dict[str, dict[str, Any]]:
    return {cat: {} for cat in CATEGORY_MAP}


def _clean_aliases(aliases: list[str] | str | None) -> list[str]:
    if not aliases:
        return []
    if isinstance(aliases, str):
        raw_items = re.split(r"[,;|\n]+", aliases)
    else:
        raw_items = [str(x) for x in aliases]
    seen: set[str] = set()
    out: list[str] = []
    for item in raw_items:
        s = item.strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def parse_glossary_full(val: Any) -> tuple[str, str, str, list[str]]:
    """Normalize any glossary entry into (translation, gender_code, note, aliases)."""
    if isinstance(val, dict):
        t = str(val.get("t", "")).strip()
        g = str(val.get("g", "")).strip().lower()
        n = str(val.get("n", "")).strip()
        a = _clean_aliases(val.get("a"))
        return t, g, n, a
    return str(val).strip(), "", "", []


def parse_glossary_entry(val: Any) -> tuple[str, str, str]:
    """Return (translation, gender_code, note)."""
    t, g, n, _ = parse_glossary_full(val)
    return t, g, n


def parse_glossary_value(val: Any) -> tuple[str, str]:
    """Backward-compatible helper returning (translation, gender_code)."""
    t, g, _, _ = parse_glossary_full(val)
    return t, g


def build_glossary_value(
    translation: str,
    gender_code: str = "",
    note: str = "",
    aliases: list[str] | str | None = None,
) -> str | dict[str, Any]:
    """Serialize entry into compact JSON format (plain string if no metadata)."""
    t = translation.strip()
    g = gender_code.strip().lower()
    n = note.strip()
    a = _clean_aliases(aliases)
    if g not in GENDER_PROMPT_MAP:
        g = ""
    if not g and not n and not a:
        return t
    obj: dict[str, Any] = {"t": t}
    if g:
        obj["g"] = g
    if n:
        obj["n"] = n
    if a:
        obj["a"] = a
    return obj


def format_value_display(val: Any) -> str:
    """Human-readable representation like 'Сон Джинву [М] (ГГ)'."""
    t, g, n, _a = parse_glossary_full(val)
    rev_tag = {v: k for k, v in GENDER_TAG_MAP.items()}
    res = f"{t} [{rev_tag[g]}]" if (g and g in rev_tag) else t
    if n:
        res += f" ({n})"
    return res


def flatten_glossary_for_prompt(glossary: dict[str, dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Convert structured glossary entries into AI-readable strings with gender, notes, and aliases."""
    ai_glossary: dict[str, dict[str, str]] = {}
    for cat, terms in glossary.items():
        if not isinstance(terms, dict) or not terms:
            continue
        ai_cat: dict[str, str] = {}
        for orig, val in terms.items():
            t, g, n, a = parse_glossary_full(val)
            meta_parts: list[str] = []
            if g and g in GENDER_PROMPT_MAP:
                meta_parts.append(f"Пол: {GENDER_PROMPT_MAP[g]}")
            if n:
                meta_parts.append(f"Прим.: {n}")
            if a:
                meta_parts.append(f"Вар.: {', '.join(a)}")
            if meta_parts:
                ai_cat[orig] = f"{t} ({'; '.join(meta_parts)})"
            else:
                ai_cat[orig] = t
        if ai_cat:
            ai_glossary[cat] = ai_cat
    return ai_glossary


def load_glossary(project_dir: str) -> dict[str, dict[str, Any]]:
    """Load glossary.json with automatic mtime+size caching for instant repeated access."""
    path = os.path.abspath(os.path.join(project_dir, "glossary.json"))
    try:
        st = os.stat(path)
        cached = _GLOSSARY_CACHE.get(path)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return copy.deepcopy(cached[2])
    except OSError:
        _GLOSSARY_CACHE.pop(path, None)
        return empty_glossary()

    data = load_json_safe(path)
    if not isinstance(data, dict):
        return empty_glossary()

    result = empty_glossary()
    for cat, terms in data.items():
        if isinstance(terms, dict):
            result[cat] = dict(terms)

    try:
        st = os.stat(path)
        _GLOSSARY_CACHE[path] = (st.st_mtime_ns, st.st_size, copy.deepcopy(result))
    except OSError:
        pass
    return result


def save_glossary(project_dir: str, data: dict[str, dict[str, Any]]) -> None:
    path = os.path.abspath(os.path.join(project_dir, "glossary.json"))
    atomic_write_json(path, data, indent=2)
    try:
        st = os.stat(path)
        _GLOSSARY_CACHE[path] = (st.st_mtime_ns, st.st_size, copy.deepcopy(data))
    except OSError:
        _GLOSSARY_CACHE.pop(path, None)


def backup_glossary(project_dir: str, chapter_label: str = "") -> str | None:
    """Create timestamped glossary backup and rotate old backups."""
    glos_path = os.path.join(project_dir, "glossary.json")
    if not os.path.exists(glos_path):
        return None
    bdir = os.path.join(project_dir, "glossary_backups")
    os.makedirs(bdir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = f"_ch{chapter_label}" if chapter_label else ""
    dest = os.path.join(bdir, f"glos_{ts}{suffix}.json")
    shutil.copy2(glos_path, dest)

    all_backups = sorted(glob.glob(os.path.join(bdir, "glos_*.json")), key=os.path.getmtime)
    if len(all_backups) > MAX_BACKUPS:
        for old_path in all_backups[: len(all_backups) - MAX_BACKUPS]:
            try:
                os.remove(old_path)
            except OSError:
                pass
    return dest


def list_glossary_backups(project_dir: str) -> list[str]:
    bdir = os.path.join(project_dir, "glossary_backups")
    if not os.path.isdir(bdir):
        return []
    files = glob.glob(os.path.join(bdir, "*.json"))
    files.sort(key=os.path.getmtime, reverse=True)
    return files


# --- AI RESPONSE PARSING ---

_RE_GLOSSARY_SPLIT = re.compile(
    r"(?:\r?\n\s*(?:\*{3,}|-{3,}|_{3,})\s*)?"
    r"(?:\r?\n\s*)*"
    r"(?:#{1,6}\s*)?"
    r"(?:\*\*|__)?"
    r"\[?\s*UPDATED_GLOSSARY\s*\]?"
    r"(?:\*\*|__)?"
    r"\s*:?",
    re.IGNORECASE,
)

_RE_GENDER_SUFFIX = re.compile(r"\s*\[(М|Ж|Ср|Мн|M|F|N|PL)\]\s*$", re.IGNORECASE)

_GENDER_NORMALIZE = {
    "м": "m",
    "ж": "f",
    "ср": "n",
    "мн": "pl",
    "m": "m",
    "f": "f",
    "n": "n",
    "pl": "pl",
}


@dataclass
class ParsedAIResponse:
    translation_text: str
    raw_json_str: str | None
    parsed_glossary: dict[str, dict[str, Any]] | None
    has_marker: bool
    json_error: str | None = None


def _clean_json_text(raw: str) -> str:
    """Clean common LLM JSON flaws: code fences, // comments, trailing commas, ellipses."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()

    s = text.find("{")
    e = text.rfind("}")
    if s == -1 or e == -1 or e <= s:
        return text
    text = text[s : e + 1]

    cleaned_lines: list[str] = []
    for line in text.splitlines():
        if "<--" in line:
            line = line[: line.find("<--")].rstrip()
        in_str = False
        esc = False
        cut_at = None
        for i, ch in enumerate(line):
            if esc:
                esc = False
                continue
            if ch == "\\" and in_str:
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
            elif not in_str and ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
                cut_at = i
                break
        if cut_at is not None:
            line = line[:cut_at].rstrip()
        if line.strip() in ("...", "…"):
            continue
        cleaned_lines.append(line)

    text = "\n".join(cleaned_lines)
    text = re.sub(r",\s*([}\]])", r"\1", text)
    return text


def _normalize_ai_entry_value(raw_val: Any) -> str | dict[str, Any]:
    """Parse AI-returned value into canonical glossary format."""
    if isinstance(raw_val, dict):
        t = str(raw_val.get("t", raw_val.get("translation", ""))).strip()
        g = str(raw_val.get("g", raw_val.get("gender", ""))).strip().lower()
        n = str(raw_val.get("n", raw_val.get("note", ""))).strip()
        a = _clean_aliases(raw_val.get("a", raw_val.get("aliases")))
        g = _GENDER_NORMALIZE.get(g, g)
        return build_glossary_value(t, g, n, a)

    val_str = str(raw_val).strip()
    m_paren = re.search(
        r"\s*\(Пол:\s*(Мужской|Женский|Средний|Мн\.?ч\.?)(?:;\s*Прим\.?:\s*([^;)]+))?(?:;\s*Вар\.?:\s*([^)]+))?\)\s*$",
        val_str,
        re.IGNORECASE,
    )
    if m_paren:
        word = m_paren.group(1).lower()
        g_map = {"мужской": "m", "женский": "f", "средний": "n"}
        g_code = g_map.get(word, "pl" if word.startswith("мн") else "")
        note = (m_paren.group(2) or "").strip()
        aliases = _clean_aliases(m_paren.group(3))
        clean = val_str[: m_paren.start()].strip()
        return build_glossary_value(clean, g_code, note, aliases)

    m = _RE_GENDER_SUFFIX.search(val_str)
    if m:
        g_code = _GENDER_NORMALIZE.get(m.group(1).lower(), "")
        clean = val_str[: m.start()].strip()
        return build_glossary_value(clean, g_code)
    return val_str


def parse_ai_response(response_text: str) -> ParsedAIResponse:
    """Split AI output into clean translation text + normalized glossary update dict."""
    m = _RE_GLOSSARY_SPLIT.search(response_text)
    if not m:
        return ParsedAIResponse(
            translation_text=response_text.strip(),
            raw_json_str=None,
            parsed_glossary=None,
            has_marker=False,
        )

    trans = response_text[: m.start()].rstrip()
    trans = re.sub(r"(?:\r?\n\s*(?:\*{3,}|-{3,}|_{3,})\s*)+$", "", trans).rstrip()

    tail = response_text[m.end() :].strip()
    cleaned_json = _clean_json_text(tail)

    try:
        raw_obj = json.loads(cleaned_json)
        if not isinstance(raw_obj, dict):
            return ParsedAIResponse(
                translation_text=trans,
                raw_json_str=cleaned_json,
                parsed_glossary=None,
                has_marker=True,
                json_error="Корневой элемент JSON не является объектом.",
            )
    except json.JSONDecodeError as exc:
        return ParsedAIResponse(
            translation_text=trans,
            raw_json_str=cleaned_json,
            parsed_glossary=None,
            has_marker=True,
            json_error=f"Ошибка парсинга JSON: {exc}",
        )

    normalized: dict[str, dict[str, Any]] = {}
    for cat, terms in raw_obj.items():
        if not isinstance(terms, dict):
            continue
        cat_clean = str(cat).strip()
        for k, v in terms.items():
            key_clean = str(k).strip()
            if not key_clean or key_clean in ("...", "OriginalName"):
                continue
            val_norm = _normalize_ai_entry_value(v)
            t_str, _, _, _ = parse_glossary_full(val_norm)
            if not t_str or t_str in ("...", "Перевод"):
                continue
            normalized.setdefault(cat_clean, {})[key_clean] = val_norm

    return ParsedAIResponse(
        translation_text=trans,
        raw_json_str=cleaned_json,
        parsed_glossary=normalized,
        has_marker=True,
        json_error=None,
    )


# --- TRANSLATION QA VALIDATOR, CONSISTENCY CHECK & AUTO-FIX ---

_RE_LEAKED_META = re.compile(r"\s*\((?:Пол|Прим\.?|Вар\.?)\s*:\s*[^)]+\)", re.IGNORECASE)
_RE_LEAKED_BRACKET_TAG = re.compile(r"\s*\[(?:М|Ж|Ср|Мн)\](?=[\s.,!?;:\-—]|$)")
_RE_CJK_CHARS = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+")
_RE_AI_CHATTER_LINE = re.compile(
    r"^\s*(?:вот\s+(?:ваш\s+|литературный\s+)?перевод[^\n]*|конечно[,!]?\s+вот[^\n]*|перевод\s+главы\s*:?[^\n]*|here\s+is\s+the\s+translation[^\n]*)\s*$",
    re.IGNORECASE,
)
_RE_DIALOGUE_HYPHEN = re.compile(r"^([ \t]*)(?:-{1,2}|–)\s+(?=\S)", re.MULTILINE)
_RE_RUS_WORDS = re.compile(r"[а-яёa-z0-9]+", re.IGNORECASE)


@dataclass
class QAIssue:
    severity: str  # "error" or "warning"
    title: str
    snippet: str


def _stem_word_ru(word: str) -> str:
    """Lightweight Russian/Latin prefix stemmer so inflected cases match glossary terms."""
    w = word.lower().replace("ё", "е")
    n = len(w)
    if n <= 3:
        return w
    if n <= 5:
        return w[: n - 1]
    if n <= 8:
        return w[: n - 2]
    return w[: max(5, int(n * 0.7))]


def check_glossary_consistency(
    translation_text: str,
    used_glossary: dict[str, dict[str, Any]] | None,
) -> list[QAIssue]:
    """Check whether key glossary terms sent in the prompt actually appeared in the translation."""
    if not used_glossary or not translation_text.strip():
        return []

    norm_text = translation_text.lower().replace("ё", "е")
    issues: list[QAIssue] = []

    # Check characters and major terms (skip very short ambiguous 1-2 char words)
    priority_cats = ("characters", "locations_organizations", "items_skills_stats", "ranks_cultivation")
    for cat in priority_cats:
        terms = used_glossary.get(cat)
        if not isinstance(terms, dict):
            continue
        for orig, val in terms.items():
            trans, _, _, _ = parse_glossary_full(val)
            words = [w for w in _RE_RUS_WORDS.findall(trans) if len(w) >= 3]
            if not words:
                continue
            # Require at least one significant word stem (or all stems for 2-word names? At least the longest/most specific word)
            # For multi-word character names like "Сон Джинву", the author often writes just "Джинву" ->
            # checking if ANY significant word (len >= 4) stem appears avoids false alarms!
            sig_words = [w for w in words if len(w) >= 4] or words
            found = any(_stem_word_ru(w) in norm_text for w in sig_words)
            if not found:
                issues.append(
                    QAIssue(
                        "warning",
                        "Термин из глоссария не найден в переводе (возможно, переведён иначе)",
                        f"{orig} → {trans}",
                    )
                )
                if len(issues) >= 10:
                    return issues
    return issues


def validate_translation_qa(
    translation_text: str,
    used_glossary: dict[str, dict[str, Any]] | None = None,
) -> list[QAIssue]:
    """Inspect translated prose for common LLM mistakes + glossary adherence."""
    issues: list[QAIssue] = []
    text = translation_text.strip()
    if len(text) < 40:
        issues.append(QAIssue("warning", "Подозрительно короткий перевод", f"Всего {len(text)} симв."))

    first_line = text.splitlines()[0] if text else ""
    if _RE_AI_CHATTER_LINE.match(first_line):
        issues.append(QAIssue("warning", "Вступительная фраза ИИ в начале", first_line[:90]))

    for m in _RE_LEAKED_META.finditer(text):
        issues.append(QAIssue("error", "Утечка служебной пометки (Пол/Прим./Вар.) в текст", m.group(0).strip()))
        if len(issues) > 12:
            break

    for m in _RE_LEAKED_BRACKET_TAG.finditer(text):
        start = max(0, m.start() - 18)
        end = min(len(text), m.end() + 10)
        issues.append(QAIssue("error", "Утечка тега пола [М]/[Ж] в текст", text[start:end].strip()))
        if len(issues) > 15:
            break

    cjk_hits = _RE_CJK_CHARS.findall(text)
    if cjk_hits:
        sample = ", ".join(dict.fromkeys(cjk_hits[:6]))
        issues.append(
            QAIssue(
                "error",
                f"Найдены непереведённые иероглифы/хангыль/кана ({len(cjk_hits)} фрагм.)",
                sample,
            )
        )

    broken_md_lines = 0
    for line in text.splitlines():
        stripped = line.strip()
        if stripped in ("***", "---", "___"):
            continue
        if stripped.count("**") % 2 == 1:
            broken_md_lines += 1
    if broken_md_lines:
        issues.append(
            QAIssue("warning", "Незакрытая жирная разметка (**)", f"Строк с нечётным '**': {broken_md_lines}")
        )

    if used_glossary:
        issues.extend(check_glossary_consistency(text, used_glossary))

    return issues


def auto_fix_translation(full_response_text: str) -> tuple[str, list[str]]:
    """Automatically fix mechanical LLM mistakes in translation text while preserving [UPDATED_GLOSSARY].

    Returns (fixed_full_text, list_of_applied_fix_descriptions).
    """
    m = _RE_GLOSSARY_SPLIT.search(full_response_text)
    if m:
        prose = full_response_text[: m.start()]
        tail = full_response_text[m.start() :]
    else:
        prose = full_response_text
        tail = ""

    fixes: list[str] = []

    # 1. Strip AI introductory chatter line(s)
    lines = prose.splitlines()
    removed_chatter = 0
    while lines and (not lines[0].strip() or _RE_AI_CHATTER_LINE.match(lines[0])):
        if _RE_AI_CHATTER_LINE.match(lines[0]):
            removed_chatter += 1
            lines.pop(0)
            while lines and not lines[0].strip():
                lines.pop(0)
        else:
            break
    if removed_chatter:
        prose = "\n".join(lines)
        fixes.append(f"Удалено вступительных фраз ИИ: {removed_chatter}")

    # 2. Remove leaked (Пол: ... / Прим.: ... / Вар.: ...)
    prose, cnt_meta = _RE_LEAKED_META.subn("", prose)
    if cnt_meta:
        fixes.append(f"Удалено утечек (Пол/Прим.): {cnt_meta}")

    # 3. Remove leaked [М]/[Ж]/[Ср]/[Мн]
    prose, cnt_tags = _RE_LEAKED_BRACKET_TAG.subn("", prose)
    if cnt_tags:
        fixes.append(f"Удалено утечек тегов [М]/[Ж]: {cnt_tags}")

    # 4. Normalize leading dialogue hyphens (- / -- / –) into em-dash (— ), skipping > quote blocks & markdown bullets
    new_lines: list[str] = []
    cnt_dash = 0
    for line in prose.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(">") or stripped.startswith("* ") or stripped.startswith("- **"):
            new_lines.append(line)
            continue
        fixed_line, n = _RE_DIALOGUE_HYPHEN.subn(r"\1— ", line, count=1)
        if n:
            cnt_dash += n
        new_lines.append(fixed_line)
    if cnt_dash:
        prose = "\n".join(new_lines)
        fixes.append(f"Заменено дефисов на тире «— » в диалогах: {cnt_dash}")

    # 5. Collapse 3+ consecutive blank lines & double spaces before punctuation
    prose_norm, cnt_blanks = re.subn(r"\n{3,}", "\n\n", prose)
    if cnt_blanks:
        prose = prose_norm
        fixes.append("Убраны лишние пустые строки")

    prose = re.sub(r"[ \t]+([.,!?;:])", r"\1", prose)

    result = prose.rstrip() + ("\n\n" + tail.lstrip() if tail else "")
    return result, fixes


# --- GLOSSARY DIFFING ---

@dataclass
class GlossaryChange:
    category: str
    original: str
    old_value: Any | None
    new_value: Any
    kind: str  # "new", "update", "category_conflict"
    existing_category: str | None = None
    selected: bool = True


def compute_glossary_diff(
    current: dict[str, dict[str, Any]],
    incoming: dict[str, dict[str, Any]],
) -> list[GlossaryChange]:
    """Compare incoming AI terms against current glossary without mutating."""
    key_index: dict[str, tuple[str, Any]] = {}
    for cat, terms in current.items():
        if isinstance(terms, dict):
            for k, v in terms.items():
                key_index[k] = (cat, v)

    changes: list[GlossaryChange] = []
    for cat, terms in incoming.items():
        for orig, new_val in terms.items():
            if cat in current and orig in current[cat]:
                old_val = current[cat][orig]
                old_t, old_g, old_n, old_a = parse_glossary_full(old_val)
                new_t, new_g, new_n, new_a = parse_glossary_full(new_val)
                merged_aliases = _clean_aliases(old_a + new_a)
                merged_val = build_glossary_value(new_t, new_g or old_g, new_n or old_n, merged_aliases)
                if old_val == merged_val:
                    continue
                only_gender_added = (old_t == new_t) and (not old_g) and bool(new_g)
                changes.append(
                    GlossaryChange(
                        category=cat,
                        original=orig,
                        old_value=old_val,
                        new_value=merged_val,
                        kind="update",
                        existing_category=cat,
                        selected=only_gender_added,
                    )
                )
            elif orig in key_index:
                ex_cat, ex_val = key_index[orig]
                if ex_val == new_val:
                    continue
                changes.append(
                    GlossaryChange(
                        category=cat,
                        original=orig,
                        old_value=ex_val,
                        new_value=new_val,
                        kind="category_conflict",
                        existing_category=ex_cat,
                        selected=False,
                    )
                )
            else:
                changes.append(
                    GlossaryChange(
                        category=cat,
                        original=orig,
                        old_value=None,
                        new_value=new_val,
                        kind="new",
                        selected=True,
                    )
                )
    return changes


def apply_glossary_changes(
    current: dict[str, dict[str, Any]],
    changes: list[GlossaryChange],
) -> tuple[dict[str, dict[str, Any]], int]:
    """Apply selected GlossaryChange entries and return (updated_glossary, applied_count)."""
    updated = {cat: dict(terms) for cat, terms in current.items()}
    applied = 0
    for ch in changes:
        if not ch.selected:
            continue
        if ch.kind == "category_conflict" and ch.existing_category:
            updated.setdefault(ch.existing_category, {})[ch.original] = ch.new_value
        else:
            updated.setdefault(ch.category, {})[ch.original] = ch.new_value
        applied += 1
    return updated, applied


# --- DIAGNOSTICS & CSV I/O ---

@dataclass
class GlossaryDiagnostics:
    total_terms: int = 0
    per_category: dict[str, int] = field(default_factory=dict)
    duplicate_keys: list[tuple[str, list[str]]] = field(default_factory=list)
    characters_missing_gender: list[str] = field(default_factory=list)
    empty_translations: list[tuple[str, str]] = field(default_factory=list)
    with_notes_count: int = 0
    with_aliases_count: int = 0


def diagnose_glossary(glossary: dict[str, dict[str, Any]]) -> GlossaryDiagnostics:
    diag = GlossaryDiagnostics()
    key_cats: dict[str, list[str]] = {}
    for cat, terms in glossary.items():
        if not isinstance(terms, dict):
            continue
        diag.per_category[cat] = len(terms)
        diag.total_terms += len(terms)
        for orig, val in terms.items():
            key_cats.setdefault(orig, []).append(cat)
            t, g, n, a = parse_glossary_full(val)
            if not t:
                diag.empty_translations.append((cat, orig))
            if cat == "characters" and not g:
                diag.characters_missing_gender.append(orig)
            if n:
                diag.with_notes_count += 1
            if a:
                diag.with_aliases_count += 1
    for orig, cats in key_cats.items():
        if len(cats) > 1:
            diag.duplicate_keys.append((orig, cats))
    return diag


def export_glossary_csv(glossary: dict[str, dict[str, Any]], filepath: str) -> int:
    """Export glossary to UTF-8 BOM CSV (Excel-friendly on Windows)."""
    count = 0
    with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["category", "original", "translation", "gender", "note", "aliases"])
        for cat, terms in glossary.items():
            if not isinstance(terms, dict):
                continue
            for orig, val in terms.items():
                t, g, n, a = parse_glossary_full(val)
                writer.writerow([cat, orig, t, g, n, "; ".join(a)])
                count += 1
    return count


def import_glossary_csv(filepath: str) -> dict[str, dict[str, Any]]:
    """Import glossary from CSV (supports 4-, 5-, and 6-column layouts)."""
    imported = empty_glossary()
    with open(filepath, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cat = (row.get("category") or "events_concepts_terms").strip()
            orig = (row.get("original") or "").strip()
            trans = (row.get("translation") or "").strip()
            gender = (row.get("gender") or "").strip().lower()
            note = (row.get("note") or "").strip()
            aliases = _clean_aliases(row.get("aliases"))
            if not orig or not trans:
                continue
            imported.setdefault(cat, {})[orig] = build_glossary_value(trans, gender, note, aliases)
    return imported
