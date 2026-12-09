"""Glossary term filtering engine: C++17 native backend (v2.0) + high-parity Python fallback."""

from __future__ import annotations

import ctypes
import os
import platform
import re
import time
from ctypes import POINTER, c_char_p, c_int, c_uint8, c_uint32
from dataclasses import dataclass, field
from typing import Any

from .config import BASE_DIR

# Match codes returned by both C++ and Python backends
MATCH_NONE = 0
MATCH_EXACT = 1
MATCH_CONDENSED = 2
MATCH_FUZZY = 3
MATCH_PARTIAL = 4

MATCH_LABELS = {
    MATCH_NONE: "Нет",
    MATCH_EXACT: "Точное",
    MATCH_CONDENSED: "Слитное/CJK",
    MATCH_FUZZY: "Опечатка (Fuzzy)",
    MATCH_PARTIAL: "Часть термина",
}

FLAG_CONDENSED = 1 << 0
FLAG_FUZZY = 1 << 1
FLAG_PARTIAL = 1 << 2
FLAG_ALL = FLAG_CONDENSED | FLAG_FUZZY | FLAG_PARTIAL

# Stop-words mirrored from native/glossary_filter.cpp
STOP_WORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into",
    "over", "under", "upon", "about", "after", "before", "between",
    "through", "without", "within", "their", "there", "where", "which",
    "lord", "lady", "king", "queen", "prince", "princess", "emperor",
    "empress", "master", "grand", "great", "high", "elder", "chief",
    "saint", "knight", "duke", "count", "baron", "captain", "leader",
    "dark", "light", "black", "white", "gold", "golden", "silver",
    "blue", "crimson", "blood", "shadow", "flame", "fire", "frost",
    "storm", "wind", "earth", "iron", "steel", "stone", "star",
    "sword", "blade", "spear", "staff", "shield", "armor", "crown",
    "ring", "crystal", "potion", "scroll", "book", "soul", "spirit",
    "magic", "mana", "aura", "power", "force", "skill", "level",
    "rank", "class", "grade", "stage", "realm", "world", "system",
    "guild", "tower", "dungeon", "gate", "kingdom", "empire", "city",
    "town", "village", "forest", "mountain", "island", "valley",
    "academy", "school", "temple", "church", "palace", "castle",
    "house", "family", "clan", "sect", "order", "group", "team",
    "dragon", "demon", "angel", "beast", "monster", "hunter", "player",
    "first", "second", "third", "ancient", "divine", "holy", "evil",
    "heaven", "heavenly", "immortal", "eternal", "supreme", "royal",
    "король", "принц", "мастер", "лорд", "тёмный", "темный",
    "светлый", "великий", "древний", "меч", "магия", "гильдия",
    "башня", "город", "клан", "секта", "орден", "империя", "дракон",
})


@dataclass
class MatchedTerm:
    category: str
    original: str
    value: Any
    match_code: int
    matched_via: str = ""  # non-empty when matched through an alias

    @property
    def match_label(self) -> str:
        base = MATCH_LABELS.get(self.match_code, "?")
        if self.matched_via and self.matched_via != self.original:
            return f"{base} (алиас: {self.matched_via})"
        return base


@dataclass
class FilterResult:
    filtered_glossary: dict[str, dict[str, Any]]
    matches: list[MatchedTerm] = field(default_factory=list)
    total_terms: int = 0
    matched_count: int = 0
    elapsed_ms: float = 0.0
    backend: str = "Python"


# --- NATIVE C++ BRIDGE ---

class NativeFilterBridge:
    """Loads glossary_filter.{dll,so,dylib} and exposes v2 (or v1) API."""

    _loaded: bool = False
    _lib: Any = None
    _version: int = 0
    _has_ex: bool = False
    _lib_path: str | None = None
    _last_error: str | None = None
    _dll_dir_handles: list[Any] = []

    @classmethod
    def _candidate_names(cls) -> list[str]:
        sys_name = platform.system()
        if sys_name == "Windows":
            return ["glossary_filter.dll"]
        if sys_name == "Darwin":
            return ["glossary_filter.dylib", "glossary_filter.so"]
        return ["glossary_filter.so"]

    @classmethod
    def _try_load_cdll(cls, abs_path: str) -> Any:
        if platform.system() != "Windows":
            return ctypes.CDLL(abs_path)

        # 1. Standard load
        try:
            return ctypes.CDLL(abs_path)
        except OSError:
            pass

        # 2. Windows Python 3.8+ ignores PATH and MinGW runtime dirs unless winmode=0
        #    and/or os.add_dll_directory() is used (common when compiled with g++/MinGW/WinLibs).
        dll_dir = os.path.dirname(abs_path)
        add_dir = getattr(os, "add_dll_directory", None)
        if add_dir is not None:
            dirs_to_add: list[str] = [dll_dir]
            for extra in (
                r"C:\msys64\ucrt64\bin",
                r"C:\msys64\mingw64\bin",
                r"C:\msys64\clang64\bin",
                r"C:\mingw64\bin",
                r"C:\MinGW\bin",
                r"C:\TDM-GCC-64\bin",
            ):
                if os.path.isdir(extra) and extra not in dirs_to_add:
                    dirs_to_add.append(extra)
            for entry in os.environ.get("PATH", "").split(os.pathsep):
                entry = entry.strip().strip('"')
                if entry and os.path.isdir(entry) and entry not in dirs_to_add:
                    dirs_to_add.append(entry)
            for d in dirs_to_add[:40]:
                try:
                    cls._dll_dir_handles.append(add_dir(d))
                except OSError:
                    pass

        try:
            return ctypes.CDLL(abs_path, winmode=0)
        except TypeError:
            return ctypes.CDLL(abs_path)

    @classmethod
    def load(cls) -> Any:
        if cls._loaded:
            return cls._lib
        cls._loaded = True
        cls._last_error = None

        search_dirs = [
            BASE_DIR,
            os.getcwd(),
            os.path.join(BASE_DIR, "native"),
        ]
        found_any_file = False
        last_exc: Exception | None = None

        for directory in search_dirs:
            for name in cls._candidate_names():
                candidate = os.path.join(directory, name)
                if not os.path.isfile(candidate):
                    continue
                found_any_file = True
                try:
                    lib = cls._try_load_cdll(os.path.abspath(candidate))
                    cls._configure_lib(lib, candidate)
                    return cls._lib
                except Exception as exc:
                    last_exc = exc
                    print(f"[NativeFilterBridge] Failed loading {candidate}: {exc}")

        if not found_any_file:
            cls._last_error = "нет glossary_filter.dll рядом с EXE"
        elif last_exc is not None:
            cls._last_error = str(last_exc)[:80]
        return None

    @classmethod
    def _configure_lib(cls, lib: Any, path: str) -> None:
        # Check optional v2 functions
        if hasattr(lib, "glossary_filter_version"):
            lib.glossary_filter_version.argtypes = []
            lib.glossary_filter_version.restype = c_int
            cls._version = int(lib.glossary_filter_version())
        else:
            cls._version = 100

        if hasattr(lib, "filter_glossary_ex"):
            lib.filter_glossary_ex.argtypes = [
                c_char_p,
                POINTER(c_char_p),
                c_int,
                c_uint32,
                POINTER(c_uint8),
            ]
            lib.filter_glossary_ex.restype = None
            cls._has_ex = True

        if hasattr(lib, "filter_glossary"):
            lib.filter_glossary.argtypes = [
                c_char_p,
                POINTER(c_char_p),
                c_int,
                POINTER(c_uint8),
            ]
            lib.filter_glossary.restype = None
        else:
            raise RuntimeError("Library missing filter_glossary symbol")

        cls._lib = lib
        cls._lib_path = path

    @classmethod
    def backend_label(cls) -> str:
        if cls.load() is None:
            if cls._last_error:
                return f"Python ({cls._last_error})"
            return "Python"
        if cls._version >= 200:
            return f"C++ v{cls._version // 100}.{cls._version % 100}"
        return "C++ v1 (legacy)"

    @classmethod
    def filter_keys(cls, raw_text: str, keys: list[str], flags: int = FLAG_ALL) -> list[int] | None:
        lib = cls.load()
        if lib is None:
            return None
        count = len(keys)
        if count == 0:
            return []

        raw_bytes = raw_text.encode("utf-8")
        encoded = [k.encode("utf-8") for k in keys]
        c_keys = (c_char_p * count)(*encoded)
        c_results = (c_uint8 * count)()

        if cls._has_ex:
            lib.filter_glossary_ex(raw_bytes, c_keys, count, c_uint32(flags), c_results)
        else:
            lib.filter_glossary(raw_bytes, c_keys, count, c_results)

        return [int(c_results[i]) for i in range(count)]


# --- HIGH-PARITY PYTHON FALLBACK ---

_FULLWIDTH_TRANS = str.maketrans(
    "ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
    "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ"
    "０１２３４５６７８９",
    "abcdefghijklmnopqrstuvwxyz"
    "abcdefghijklmnopqrstuvwxyz"
    "0123456789",
)

_RE_WORD = re.compile(r"[a-z0-9_\u00c0-\u024f\u0400-\u04ff]+")
_RE_SPLIT_PARTS = re.compile(r"[\s\u00a0\u3000\-_\u00b7\u30fb]+")


def _normalize_text(text: str) -> str:
    return text.translate(_FULLWIDTH_TRANS).lower()


def _is_cjk_char(ch: str) -> bool:
    o = ord(ch)
    return (
        (0x4E00 <= o <= 0x9FFF)
        or (0x3400 <= o <= 0x4DBF)
        or (0xAC00 <= o <= 0xD7AF)
        or (0x1100 <= o <= 0x11FF)
        or (0x3130 <= o <= 0x318F)
        or (0x3040 <= o <= 0x309F)
        or (0x30A0 <= o <= 0x30FF)
        or (0x20000 <= o <= 0x2A6DF)
    )


def _is_word_char(ch: str) -> bool:
    o = ord(ch)
    if (97 <= o <= 122) or (48 <= o <= 57) or o == 95:
        return True
    if (0x00C0 <= o <= 0x024F) and o not in (0x00D7, 0x00F7):
        return True
    if 0x0400 <= o <= 0x04FF:
        return True
    return False


def _is_ignorable(ch: str) -> bool:
    o = ord(ch)
    if o < 128:
        return not ((97 <= o <= 122) or (48 <= o <= 57))
    if o in (0x00A0, 0x3000, 0xFEFF, 0x00B7, 0x30FB, 0xFF65):
        return True
    if (0x2000 <= o <= 0x206F) or (0x3001 <= o <= 0x303F):
        return True
    if (
        (0xFF01 <= o <= 0xFF0F)
        or (0xFF1A <= o <= 0xFF20)
        or (0xFF3B <= o <= 0xFF40)
        or (0xFF5B <= o <= 0xFF64)
    ):
        return True
    return False


def _condense_with_map(norm_text: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    pos_map: list[int] = []
    for i, ch in enumerate(norm_text):
        if not _is_ignorable(ch):
            chars.append(ch)
            pos_map.append(i)
    return "".join(chars), pos_map


def _semi_global_damerau(
    window: str,
    pat: str,
    max_k: int,
    win_start: int,
    require_left_boundary: bool,
    cond_to_raw: list[int],
    raw_lower: str,
) -> bool:
    m = len(pat)
    n = len(window)
    if m == 0 or n == 0:
        return False

    dp = [[max_k + 1] * (n + 1) for _ in range(m + 1)]
    starts = [[0] * (n + 1) for _ in range(m + 1)]
    for j in range(n + 1):
        dp[0][j] = 0
        starts[0][j] = j
    for i in range(1, m + 1):
        dp[i][0] = i
        starts[i][0] = 0

    for i in range(1, m + 1):
        pc = pat[i - 1]
        row_min = max_k + 1
        prev_row = dp[i - 1]
        cur_row = dp[i]
        prev_st = starts[i - 1]
        cur_st = starts[i]
        for j in range(1, n + 1):
            tc = window[j - 1]
            cost = 0 if pc == tc else 1
            best = prev_row[j - 1] + cost
            best_s = prev_st[j - 1]

            del_c = prev_row[j] + 1
            if del_c < best:
                best = del_c
                best_s = prev_st[j]

            ins_c = cur_row[j - 1] + 1
            if ins_c < best:
                best = ins_c
                best_s = cur_st[j - 1]

            if i >= 2 and j >= 2 and pc == window[j - 2] and pat[i - 2] == tc:
                tr_c = dp[i - 2][j - 2] + 1
                if tr_c < best:
                    best = tr_c
                    best_s = starts[i - 2][j - 2]

            cur_row[j] = best
            cur_st[j] = best_s
            if best < row_min:
                row_min = best
        if row_min > max_k:
            return False

    last_dp = dp[m]
    last_st = starts[m]
    for j in range(1, n + 1):
        if last_dp[j] <= max_k:
            if not require_left_boundary:
                return True
            cond_pos = win_start + last_st[j]
            if cond_pos < len(cond_to_raw):
                raw_pos = cond_to_raw[cond_pos]
                if raw_pos == 0 or not _is_word_char(raw_lower[raw_pos - 1]):
                    return True
    return False


def python_filter_keys(raw_text: str, keys: list[str], flags: int = FLAG_ALL) -> list[int]:
    """Pure-Python indexed filter matching the C++ v2.0 algorithm."""
    raw_lower = _normalize_text(raw_text)
    raw_cond, cond_to_raw = _condense_with_map(raw_lower)
    word_set = set(_RE_WORD.findall(raw_lower))

    # Build bigram & unigram index + 64-bit char hash bits on raw_cond
    cond_bigrams: dict[str, list[int]] = {}
    cond_unigrams: dict[str, list[int]] = {}
    n_cond = len(raw_cond)
    cond_bits = [1 << (((ord(ch) * 2654435761) & 0xFFFFFFFF) >> 26) for ch in raw_cond]
    for i, ch in enumerate(raw_cond):
        cond_unigrams.setdefault(ch, []).append(i)
        if i + 1 < n_cond:
            bg = raw_cond[i : i + 2]
            cond_bigrams.setdefault(bg, []).append(i)

    results: list[int] = [MATCH_NONE] * len(keys)
    n_raw = len(raw_lower)

    for idx_k, orig in enumerate(keys):
        if not orig:
            continue
        key_lower = _normalize_text(orig)
        key_cond = "".join(ch for ch in key_lower if not _is_ignorable(ch))
        c_len = len(key_cond)
        if c_len == 0:
            continue

        has_cjk = any(_is_cjk_char(ch) for ch in key_lower)
        is_pure_word_like = all(_is_word_char(ch) or _is_ignorable(ch) for ch in key_lower)
        u_len = len(key_lower)

        # 1. Exact match
        need_bounds = (not has_cjk) and is_pure_word_like and (u_len < 4)
        if need_bounds and all(_is_word_char(ch) for ch in key_lower):
            if key_lower in word_set:
                results[idx_k] = MATCH_EXACT
                continue
        else:
            start = 0
            found_exact = False
            while True:
                pos = raw_lower.find(key_lower, start)
                if pos == -1:
                    break
                if need_bounds:
                    left_ok = pos == 0 or not _is_word_char(raw_lower[pos - 1])
                    right_ok = (pos + u_len >= n_raw) or not _is_word_char(raw_lower[pos + u_len])
                    if left_ok and right_ok:
                        found_exact = True
                        break
                    start = pos + 1
                else:
                    found_exact = True
                    break
            if found_exact:
                results[idx_k] = MATCH_EXACT
                continue

        # 2. Condensed match
        if flags & FLAG_CONDENSED:
            allow_cond = (c_len >= 2) if has_cjk else (c_len >= 4)
            if allow_cond:
                req_left = (not has_cjk) and (c_len <= 5)
                start = 0
                found_cond = False
                while True:
                    pos = raw_cond.find(key_cond, start)
                    if pos == -1:
                        break
                    if req_left:
                        raw_pos = cond_to_raw[pos]
                        if raw_pos == 0 or not _is_word_char(raw_lower[raw_pos - 1]):
                            found_cond = True
                            break
                        start = pos + 1
                    else:
                        found_cond = True
                        break
                if found_cond:
                    results[idx_k] = MATCH_CONDENSED
                    continue

        # 3. Fuzzy match (Pigeonhole + semi-global Damerau-Levenshtein)
        if flags & FLAG_FUZZY:
            allowed_errors = 0
            if has_cjk:
                if 3 <= c_len <= 5:
                    allowed_errors = 1
                elif c_len >= 6:
                    allowed_errors = 2
            else:
                if 4 <= c_len <= 7:
                    allowed_errors = 1
                elif 8 <= c_len <= 12:
                    allowed_errors = 2
                elif c_len >= 13:
                    allowed_errors = 3

            if allowed_errors > 0:
                req_left = (not has_cjk) and (c_len <= 6)
                num_pieces = allowed_errors + 1
                pat_mask = 0
                for ch in key_cond:
                    pat_mask |= 1 << (((ord(ch) * 2654435761) & 0xFFFFFFFF) >> 26)
                checked_ws: set[int] = set()
                found_fuzzy = False

                for p in range(num_pieces):
                    p_start = (c_len * p) // num_pieces
                    p_end = (c_len * (p + 1)) // num_pieces
                    piece = key_cond[p_start:p_end]
                    p_len = len(piece)
                    if p_len == 0:
                        continue

                    if p_len >= 2:
                        cands = cond_bigrams.get(piece[:2])
                    else:
                        cands = cond_unigrams.get(piece[0])
                    if not cands:
                        continue

                    for pos in cands:
                        if pos + p_len > n_cond:
                            continue
                        if p_len > 2 and raw_cond[pos : pos + p_len] != piece:
                            continue
                        est = max(0, pos - p_start)
                        ws = max(0, est - allowed_errors)
                        if ws in checked_ws:
                            continue
                        checked_ws.add(ws)
                        we = min(n_cond, est + c_len + allowed_errors + 1)

                        # Mathematical lower-bound bitmask prune
                        win_mask = 0
                        for b in cond_bits[ws:we]:
                            win_mask |= b
                        if (pat_mask & ~win_mask).bit_count() > allowed_errors:
                            continue

                        if _semi_global_damerau(
                            raw_cond[ws:we],
                            key_cond,
                            allowed_errors,
                            ws,
                            req_left,
                            cond_to_raw,
                            raw_lower,
                        ):
                            found_fuzzy = True
                            break
                    if found_fuzzy:
                        break
                if found_fuzzy:
                    results[idx_k] = MATCH_FUZZY
                    continue

        # 4. Partial match for multi-word keys
        if (flags & FLAG_PARTIAL) and _RE_SPLIT_PARTS.search(key_lower):
            parts = _RE_SPLIT_PARTS.split(key_lower)
            found_part = False
            for part in parts:
                tok = "".join(ch for ch in part if not _is_ignorable(ch))
                if not tok:
                    continue
                if any(_is_cjk_char(ch) for ch in tok):
                    if len(tok) >= 2 and tok in raw_cond:
                        found_part = True
                        break
                elif len(tok) >= 4 and all(_is_word_char(ch) for ch in tok):
                    if tok not in STOP_WORDS and tok in word_set:
                        found_part = True
                        break
            if found_part:
                results[idx_k] = MATCH_PARTIAL

    return results


# --- PUBLIC HIGH-LEVEL API ---

def filter_glossary(
    raw_text: str,
    full_glossary: dict[str, dict[str, Any]],
    *,
    smart_filter: bool = True,
    enable_condensed: bool = True,
    enable_fuzzy: bool = True,
    enable_partial: bool = True,
    force_python: bool = False,
) -> FilterResult:
    """Filter glossary terms against raw chapter text and return detailed telemetry."""
    t0 = time.perf_counter()

    entries: list[tuple[str, str, Any]] = []
    for cat, terms in full_glossary.items():
        if not isinstance(terms, dict):
            continue
        for orig, val in terms.items():
            if orig:
                entries.append((cat, str(orig), val))

    total_terms = len(entries)

    if not smart_filter:
        matches = [MatchedTerm(cat, orig, val, MATCH_EXACT) for cat, orig, val in entries]
        filtered = {
            cat: dict(terms) for cat, terms in full_glossary.items() if isinstance(terms, dict) and terms
        }
        elapsed = (time.perf_counter() - t0) * 1000.0
        return FilterResult(
            filtered_glossary=filtered,
            matches=matches,
            total_terms=total_terms,
            matched_count=total_terms,
            elapsed_ms=elapsed,
            backend="Полный (без фильтра)",
        )

    flags = 0
    if enable_condensed:
        flags |= FLAG_CONDENSED
    if enable_fuzzy:
        flags |= FLAG_FUZZY
    if enable_partial:
        flags |= FLAG_PARTIAL

    # Flatten primary keys + any configured aliases into a single fast native/Python batch call
    query_keys: list[str] = []
    query_meta: list[tuple[int, str]] = []  # (entry_idx, queried_key)
    for entry_idx, (_cat, orig, val) in enumerate(entries):
        query_keys.append(orig)
        query_meta.append((entry_idx, orig))
        if isinstance(val, dict):
            raw_aliases = val.get("a")
            if isinstance(raw_aliases, list):
                for alias in raw_aliases:
                    a_str = str(alias).strip()
                    if a_str and a_str != orig:
                        query_keys.append(a_str)
                        query_meta.append((entry_idx, a_str))

    codes: list[int] | None = None
    backend = "Python"

    if not force_python:
        codes = NativeFilterBridge.filter_keys(raw_text, query_keys, flags=flags)
        if codes is not None:
            backend = NativeFilterBridge.backend_label()

    if codes is None:
        codes = python_filter_keys(raw_text, query_keys, flags=flags)
        backend = "Python"

    # Keep best (strongest) match code per entry (Exact < Condensed < Fuzzy < Partial)
    best_per_entry: dict[int, tuple[int, str]] = {}
    for (entry_idx, qkey), code in zip(query_meta, codes):
        if not code:
            continue
        prev = best_per_entry.get(entry_idx)
        if prev is None or code < prev[0]:
            best_per_entry[entry_idx] = (code, qkey)

    filtered_glossary: dict[str, dict[str, Any]] = {}
    matches: list[MatchedTerm] = []

    for entry_idx in sorted(best_per_entry):
        cat, orig, val = entries[entry_idx]
        code, qkey = best_per_entry[entry_idx]
        filtered_glossary.setdefault(cat, {})[orig] = val
        matches.append(
            MatchedTerm(
                cat,
                orig,
                val,
                code,
                matched_via="" if qkey == orig else qkey,
            )
        )

    elapsed = (time.perf_counter() - t0) * 1000.0
    return FilterResult(
        filtered_glossary=filtered_glossary,
        matches=matches,
        total_terms=total_terms,
        matched_count=len(matches),
        elapsed_ms=elapsed,
        backend=backend,
    )


def find_highlight_spans(raw_text: str, matches: list[MatchedTerm]) -> list[tuple[int, int, int]]:
    """Locate character spans (start, end, match_code) in raw_text (including aliases)."""
    if not raw_text or not matches:
        return []

    raw_lower = _normalize_text(raw_text)
    raw_cond, cond_to_raw = _condense_with_map(raw_lower)
    spans: list[tuple[int, int, int]] = []
    n_raw = len(raw_lower)

    for m in matches:
        keys_to_check = [m.original]
        if isinstance(m.value, dict) and isinstance(m.value.get("a"), list):
            for a in m.value["a"]:
                a_s = str(a).strip()
                if a_s and a_s not in keys_to_check:
                    keys_to_check.append(a_s)

        for raw_key in keys_to_check:
            key_lower = _normalize_text(raw_key)
            if not key_lower:
                continue
            has_cjk = any(_is_cjk_char(ch) for ch in key_lower)
            found_any = False

            start = 0
            need_bounds = (not has_cjk) and len(key_lower) < 4
            while True:
                pos = raw_lower.find(key_lower, start)
                if pos == -1:
                    break
                end = pos + len(key_lower)
                if need_bounds:
                    left_ok = pos == 0 or not _is_word_char(raw_lower[pos - 1])
                    right_ok = end >= n_raw or not _is_word_char(raw_lower[end])
                    if not (left_ok and right_ok):
                        start = pos + 1
                        continue
                spans.append((pos, end, m.match_code))
                found_any = True
                start = end

            if found_any:
                continue

            key_cond = "".join(ch for ch in key_lower if not _is_ignorable(ch))
            if key_cond:
                c_start = 0
                while True:
                    c_pos = raw_cond.find(key_cond, c_start)
                    if c_pos == -1:
                        break
                    r_start = cond_to_raw[c_pos]
                    r_end = cond_to_raw[c_pos + len(key_cond) - 1] + 1
                    spans.append((r_start, r_end, m.match_code))
                    found_any = True
                    c_start = c_pos + len(key_cond)

            if found_any:
                continue

            if m.match_code == MATCH_PARTIAL:
                for part in _RE_SPLIT_PARTS.split(key_lower):
                    tok = "".join(ch for ch in part if not _is_ignorable(ch))
                    if not tok:
                        continue
                    is_cjk_tok = any(_is_cjk_char(ch) for ch in tok)
                    if (not is_cjk_tok) and (len(tok) < 4 or tok in STOP_WORDS):
                        continue
                    if is_cjk_tok and len(tok) < 2:
                        continue
                    p_start = 0
                    while True:
                        pos = raw_lower.find(tok, p_start)
                        if pos == -1:
                            break
                        end = pos + len(tok)
                        if not is_cjk_tok:
                            left_ok = pos == 0 or not _is_word_char(raw_lower[pos - 1])
                            right_ok = end >= n_raw or not _is_word_char(raw_lower[end])
                            if not (left_ok and right_ok):
                                p_start = pos + 1
                                continue
                        spans.append((pos, end, MATCH_PARTIAL))
                        p_start = end

    return spans

