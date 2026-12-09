"""Configuration, constants, themes, and atomic JSON persistence."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from typing import Any


def get_base_dir() -> str:
    """Resolve app root directory both when running via python main.py and frozen .exe."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_DIR = get_base_dir()
PROJECTS_ROOT = os.path.join(BASE_DIR, "projects")
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
GLOBAL_PROMPT_FILE = os.path.join(BASE_DIR, "global_prompt_template.txt")
VERSION_FILE = os.path.join(BASE_DIR, "version.json")

POPULAR_GENRES = [
    "Фэнтези", "LitRPG", "Система", "Реинкарнация", "Сянься", "Уся",
    "Культивация", "Боевые Искусства", "Романтика", "Гарем", "Постапокалипсис",
    "Научная фантастика", "Киберпанк", "Повседневность", "Драма", "Комедия",
    "Мистика", "Ужасы", "Психология", "Приключения", "Экшн", "Врата/Подземелья",
]

SUPPORTED_LANGUAGES = ["Корейский", "Японский", "Китайский", "Английский"]

CATEGORY_MAP = {
    "characters": "Персонажи",
    "locations_organizations": "Локации/Организации",
    "items_skills_stats": "Предметы/Навыки",
    "ranks_cultivation": "Ранги/Культивация",
    "monsters_beasts": "Монстры/Звери",
    "titles_honorifics": "Титулы/Обращения",
    "events_concepts_terms": "События/Понятия",
}
REV_CATEGORY_MAP = {v: k for k, v in CATEGORY_MAP.items()}

GENDER_UI_MAP = {
    "-": "",
    "М (Мужской)": "m",
    "Ж (Женский)": "f",
    "Ср (Средний)": "n",
    "Мн.ч": "pl",
}
REV_GENDER_UI_MAP = {v: k for k, v in GENDER_UI_MAP.items()}

GENDER_PROMPT_MAP = {
    "m": "Мужской",
    "f": "Женский",
    "n": "Средний",
    "pl": "Мн.ч",
}

GENDER_TAG_MAP = {
    "М": "m",
    "Ж": "f",
    "Ср": "n",
    "Мн": "pl",
}

THEMES = {
    "light": {
        "bg": "#f4f6f9",
        "fg": "#22252a",
        "muted_fg": "#5c6470",
        "text_bg": "#ffffff",
        "text_fg": "#111111",
        "entry_bg": "#ffffff",
        "accent": "#3b82f6",
        "accent_hover": "#2563eb",
        "success": "#16a34a",
        "success_hover": "#15803d",
        "warning": "#d97706",
        "warning_bg": "#fef3c7",
        "danger": "#dc2626",
        "danger_hover": "#b91c1c",
        "btn_bg": "#e2e8f0",
        "btn_hover": "#cbd5e1",
        "monitor_bg": "#e0f2fe",
        "monitor_fg": "#0369a1",
        "row_even": "#f1f5f9",
        "row_odd": "#ffffff",
        "diff_new_bg": "#dcfce7",
        "diff_upd_bg": "#fef9c3",
        "diff_dup_bg": "#fee2e2",
        "hl_exact": "#bbf7d0",
        "hl_fuzzy": "#fde68a",
        "hl_partial": "#bfdbfe",
        "scroll_bg": "#94a3b8",
        "scroll_trough": "#e2e8f0",
        "scroll_active": "#64748b",
        "status_bg": "#e2e8f0",
        "tag_bg": "#e2e8f0",
        "tag_fg": "#1e293b",
    },
    "dark": {
        "bg": "#1e1f22",
        "fg": "#e6e8ec",
        "muted_fg": "#9aa0a6",
        "text_bg": "#2b2d30",
        "text_fg": "#f1f3f5",
        "entry_bg": "#313338",
        "accent": "#4c9aff",
        "accent_hover": "#2684ff",
        "success": "#22c55e",
        "success_hover": "#16a34a",
        "warning": "#f59e0b",
        "warning_bg": "#453211",
        "danger": "#ef4444",
        "danger_hover": "#dc2626",
        "btn_bg": "#383a40",
        "btn_hover": "#4e5058",
        "monitor_bg": "#1e3a5f",
        "monitor_fg": "#93c5fd",
        "row_even": "#26282b",
        "row_odd": "#2b2d30",
        "diff_new_bg": "#143524",
        "diff_upd_bg": "#423310",
        "diff_dup_bg": "#451a1a",
        "hl_exact": "#16532e",
        "hl_fuzzy": "#6b4f0b",
        "hl_partial": "#1e3a5f",
        "scroll_bg": "#5c606a",
        "scroll_trough": "#18191c",
        "scroll_active": "#7d8290",
        "status_bg": "#18191c",
        "tag_bg": "#383a40",
        "tag_fg": "#f1f3f5",
    },
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "light",
    "smart_filter": True,
    "filter_condensed": True,
    "filter_fuzzy": True,
    "filter_partial": True,
    "confirm_glossary_changes": True,
    "qa_check_before_save": True,
    "auto_clear_after_save": False,
    "use_story_memory": True,
    "context_mode": "tail_3000",  # "none", "tail_3000", "full"
    "auto_monitor_after_prompt": True,
    "auto_check_updates": True,
    "last_applied_update_sha": "",
    "ignored_update_sha": "",
    "api_base_url": "https://api.openai.com/v1",
    "api_key": "",
    "api_model": "gpt-4o-mini",
    "api_temperature": 0.4,
    "api_timeout": 180,
}


def atomic_write_text(filepath: str, content: str) -> None:
    """Safely write UTF-8 text via a temporary file + atomic os.replace."""
    parent = os.path.dirname(os.path.abspath(filepath))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", dir=parent, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp_path, filepath)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def atomic_write_json(filepath: str, data: Any, indent: int = 2) -> None:
    """Safely serialize JSON in UTF-8 using atomic replace."""
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    atomic_write_text(filepath, text)


def load_json_safe(filepath: str, default: Any = None) -> Any:
    """Load UTF-8 JSON file, returning default if missing or corrupted."""
    if not os.path.exists(filepath):
        return default
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


class SettingsStore:
    """In-memory cached settings backed by settings.json (UTF-8, atomic)."""

    def __init__(self, filepath: str = SETTINGS_FILE):
        self.filepath = filepath
        self._data: dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.reload()

    def reload(self) -> dict[str, Any]:
        loaded = load_json_safe(self.filepath, default={})
        if isinstance(loaded, dict):
            self._data = {**DEFAULT_SETTINGS, **loaded}
        return self._data

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._data:
            return self._data[key]
        return default if default is not None else DEFAULT_SETTINGS.get(key)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self.save()

    def update(self, mapping: dict[str, Any]) -> None:
        self._data.update(mapping)
        self.save()

    def save(self) -> None:
        try:
            atomic_write_json(self.filepath, self._data, indent=4)
        except Exception as exc:
            print(f"[SettingsStore] Failed to save settings: {exc}")


settings = SettingsStore()
