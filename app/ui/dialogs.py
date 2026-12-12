"""Application dialogs: Project Editor, Glossary Diff, Filter Preview, Chapters, Book Export, Quick Add, QA, Updater, API."""

from __future__ import annotations

import os
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any, Callable

from .. import APP_VERSION
from ..book_exporter import export_book_docx, export_book_epub, export_book_fb2, export_book_txt
from ..chapter_service import (
    QueueItem,
    delete_chapter_files,
    get_translations_dir,
    list_chapter_numbers,
    load_queue_from_files,
    search_across_chapters,
    split_book_text_into_chapters,
)
from ..config import (
    CATEGORY_MAP,
    GENDER_UI_MAP,
    POPULAR_GENRES,
    PROJECTS_ROOT,
    REV_CATEGORY_MAP,
    SUPPORTED_LANGUAGES,
    settings,
)
from ..docx_exporter import HAS_DOCX
from ..filter_engine import FilterResult
from ..glossary_manager import (
    GlossaryChange,
    QAIssue,
    build_glossary_value,
    format_value_display,
    load_glossary,
    save_glossary,
)
from ..updater import (
    UpdateCandidate,
    apply_update_zip,
    get_downloads_dir,
    inspect_update_zip,
    restart_application,
    scan_downloads_for_update,
    trigger_cpp_rebuild,
)
from .text_editor import TextFileEditor
from .utils import center_toplevel, current_colors, open_path_in_os, setup_rus_hotkeys, style_text_widget


# --- 1. PROJECT EDITOR DIALOG ---

class ProjectEditorDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, edit_mode: bool = False, current_data: dict[str, Any] | None = None):
        super().__init__(parent)
        self.edit_mode = edit_mode
        self.current_data = current_data
        self.result: dict[str, Any] | None = None
        self.selected_genres: list[str] = []

        self.title("Редактирование проекта" if edit_mode else "Новый проект")
        self.geometry(settings.get("project_editor_geometry", "620x700"))
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)
        self.grab_set()

        container = ttk.Frame(self, padding=18)
        container.pack(fill="both", expand=True)

        ttk.Label(container, text="Название проекта / папки:", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(0, 4)
        )
        self.ent_name = ttk.Entry(container, width=40, font=("Segoe UI", 10))
        self.ent_name.pack(fill="x", pady=(0, 12))
        setup_rus_hotkeys(self.ent_name)
        if edit_mode and current_data:
            self.ent_name.insert(0, current_data["name"])

        ttk.Label(container, text="Язык оригинала:", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(0, 4)
        )
        self.cb_lang = ttk.Combobox(
            container, values=SUPPORTED_LANGUAGES, state="readonly", font=("Segoe UI", 10)
        )
        self.cb_lang.pack(fill="x", pady=(0, 12))
        if edit_mode and current_data and current_data.get("lang") in SUPPORTED_LANGUAGES:
            self.cb_lang.set(current_data["lang"])
        else:
            self.cb_lang.current(0)

        ttk.Label(container, text="Добавить жанр (Тег):", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(0, 4)
        )
        f_add_tag = ttk.Frame(container)
        f_add_tag.pack(fill="x", pady=(0, 12))

        self.cb_genres = ttk.Combobox(f_add_tag, values=POPULAR_GENRES, font=("Segoe UI", 10))
        self.cb_genres.pack(side="left", fill="x", expand=True, padx=(0, 6))
        setup_rus_hotkeys(self.cb_genres)
        ttk.Button(f_add_tag, text="Добавить", command=self.add_from_combo).pack(side="left")
        self.cb_genres.bind("<Return>", lambda e: self.add_from_combo())

        ttk.Label(container, text="Выбранные жанры:", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(0, 4)
        )
        self.f_tags = ttk.LabelFrame(container, text=" Теги ", padding=10)
        self.f_tags.pack(fill="both", expand=True, pady=(0, 14))

        self.var_regen_prompt = tk.BooleanVar(value=not edit_mode)
        if edit_mode and current_data:
            ttk.Checkbutton(
                container,
                text="Пересоздать system_instruction.txt из шаблона (перезапишет ручные правки!)",
                variable=self.var_regen_prompt,
            ).pack(anchor="w", pady=(0, 8))

            f_extra = ttk.Frame(container)
            f_extra.pack(fill="x", pady=(0, 12))
            ttk.Button(
                f_extra,
                text="📝 Локальный промпт",
                command=self.open_local_prompt_editor,
            ).pack(side="left", fill="x", expand=True, padx=(0, 4))
            ttk.Button(
                f_extra,
                text="🧠 Память сюжета (story_memory.txt)",
                command=self.open_story_memory_editor,
            ).pack(side="left", fill="x", expand=True, padx=(4, 0))

        btn_text = "Сохранить изменения" if edit_mode else "Создать проект"
        ttk.Button(container, text=btn_text, command=self.on_save, style="Accent.TButton").pack(
            fill="x", ipady=4
        )

        if edit_mode and current_data and "genres" in current_data:
            raw = current_data["genres"]
            items = [x.strip() for x in raw.split(",")] if isinstance(raw, str) else list(raw)
            for g in items:
                if g:
                    self.add_genre(g)
        elif not edit_mode:
            self.add_genre("Фэнтези")

        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def on_close(self) -> None:
        settings.set("project_editor_geometry", self.geometry())
        self.destroy()

    def add_from_combo(self) -> None:
        val = self.cb_genres.get().strip()
        if val:
            self.add_genre(val)
            self.cb_genres.set("")

    def add_genre(self, genre_name: str) -> None:
        if genre_name in self.selected_genres:
            return
        self.selected_genres.append(genre_name)
        self.refresh_tags()

    def remove_genre(self, genre_name: str) -> None:
        if genre_name in self.selected_genres:
            self.selected_genres.remove(genre_name)
            self.refresh_tags()

    def refresh_tags(self) -> None:
        for w in self.f_tags.winfo_children():
            w.destroy()
        r, c = 0, 0
        for g in self.selected_genres:
            btn = tk.Button(
                self.f_tags,
                text=f"{g}  ×",
                font=("Segoe UI", 9),
                bg=self.colors["tag_bg"],
                fg=self.colors["tag_fg"],
                activebackground=self.colors["btn_hover"],
                activeforeground=self.colors["fg"],
                relief="flat",
                bd=0,
                highlightthickness=0,
                cursor="hand2",
                padx=10,
                pady=3,
                command=lambda x=g: self.remove_genre(x),
            )
            btn.grid(row=r, column=c, padx=3, pady=3, sticky="w")
            c += 1
            if c > 4:
                c = 0
                r += 1

    def open_local_prompt_editor(self) -> None:
        if not self.current_data:
            return
        local_prompt_path = os.path.join(
            PROJECTS_ROOT, self.current_data["name"], "system_instruction.txt"
        )
        TextFileEditor(self, local_prompt_path, title="Локальный Промпт")

    def open_story_memory_editor(self) -> None:
        if not self.current_data:
            return
        mem_path = os.path.join(PROJECTS_ROOT, self.current_data["name"], "story_memory.txt")
        TextFileEditor(self, mem_path, title="Память сюжета")

    def on_save(self) -> None:
        new_name = self.ent_name.get().strip()
        if not new_name:
            messagebox.showwarning("Внимание", "Введите название проекта.", parent=self)
            return
        if any(ch in new_name for ch in r'\/:*?"<>|'):
            messagebox.showerror(
                "Недопустимое имя", 'Название папки не должно содержать символы: \\ / : * ? " < > |', parent=self
            )
            return

        old_name = self.current_data["name"] if (self.edit_mode and self.current_data) else None
        if self.edit_mode and old_name and new_name != old_name:
            old_path = os.path.join(PROJECTS_ROOT, old_name)
            new_path = os.path.join(PROJECTS_ROOT, new_name)
            if os.path.exists(new_path):
                messagebox.showerror("Ошибка", f"Папка «{new_name}» уже существует!", parent=self)
                return
            try:
                os.rename(old_path, new_path)
            except Exception as exc:
                messagebox.showerror("Ошибка переименования", str(exc), parent=self)
                return

        self.result = {
            "name": new_name,
            "lang": self.cb_lang.get(),
            "genres": list(self.selected_genres) or ["Фэнтези"],
            "regenerate_prompt": bool(self.var_regen_prompt.get()),
        }
        settings.set("project_editor_geometry", self.geometry())
        self.destroy()


# --- 2. QUICK ADD TERM DIALOG (FROM RAW RIGHT-CLICK) ---

class QuickAddTermDialog(tk.Toplevel):
    """Fast dialog to add a highlighted RAW word directly to the project's glossary."""

    def __init__(self, parent: tk.Misc, project_dir: str, initial_orig: str = ""):
        super().__init__(parent)
        self.project_dir = project_dir
        self.added = False

        self.title("Быстро добавить в глоссарий")
        center_toplevel(self, parent, 460, 380)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)
        self.grab_set()

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Категория:").pack(anchor="w")
        self.cb_cat = ttk.Combobox(frame, values=list(CATEGORY_MAP.values()), state="readonly")
        self.cb_cat.current(0)
        self.cb_cat.pack(fill="x", pady=(2, 8))

        ttk.Label(frame, text="Оригинал (Ключ):").pack(anchor="w")
        self.ent_orig = ttk.Entry(frame)
        self.ent_orig.pack(fill="x", pady=(2, 8))
        self.ent_orig.insert(0, initial_orig.strip())
        setup_rus_hotkeys(self.ent_orig)

        ttk.Label(frame, text="Перевод:").pack(anchor="w")
        self.ent_trans = ttk.Entry(frame)
        self.ent_trans.pack(fill="x", pady=(2, 8))
        setup_rus_hotkeys(self.ent_trans)
        self.ent_trans.bind("<Return>", lambda e: self._save())

        ttk.Label(frame, text="Алиасы (через запятую, опц.):").pack(anchor="w")
        self.ent_aliases = ttk.Entry(frame)
        self.ent_aliases.pack(fill="x", pady=(2, 8))
        setup_rus_hotkeys(self.ent_aliases)

        f_row = ttk.Frame(frame)
        f_row.pack(fill="x", pady=(0, 10))

        f_g = ttk.Frame(f_row)
        f_g.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Label(f_g, text="Пол:").pack(anchor="w")
        self.cb_gender = ttk.Combobox(f_g, values=list(GENDER_UI_MAP.keys()), state="readonly")
        self.cb_gender.set("-")
        self.cb_gender.pack(fill="x", pady=(2, 0))

        f_n = ttk.Frame(f_row)
        f_n.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ttk.Label(f_n, text="Примечание (опц.):").pack(anchor="w")
        self.ent_note = ttk.Entry(f_n)
        self.ent_note.pack(fill="x", pady=(2, 0))
        setup_rus_hotkeys(self.ent_note)
        self.ent_note.bind("<Return>", lambda e: self._save())

        btns = ttk.Frame(frame)
        btns.pack(fill="x", pady=(6, 0))
        ttk.Button(btns, text="Отмена", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="✨ Добавить", command=self._save, style="Success.TButton").pack(
            side="right", padx=(0, 8)
        )

        self.ent_trans.focus_set()

    def _save(self) -> None:
        orig = self.ent_orig.get().strip()
        trans = self.ent_trans.get().strip()
        if not orig or not trans:
            messagebox.showwarning("Внимание", "Заполните «Оригинал» и «Перевод».", parent=self)
            return
        cat_key = REV_CATEGORY_MAP.get(self.cb_cat.get(), "events_concepts_terms")
        g_code = GENDER_UI_MAP.get(self.cb_gender.get(), "")
        note = self.ent_note.get().strip()
        aliases = self.ent_aliases.get().strip()

        glos = load_glossary(self.project_dir)
        glos.setdefault(cat_key, {})[orig] = build_glossary_value(trans, g_code, note, aliases)
        save_glossary(self.project_dir, glos)
        self.added = True
        self.destroy()


# --- 3. GLOSSARY DIFF REVIEW DIALOG ---

class GlossaryDiffDialog(tk.Toplevel):
    """Interactive review dialog for AI-suggested glossary additions/updates."""

    def __init__(self, parent: tk.Misc, changes: list[GlossaryChange]):
        super().__init__(parent)
        self.changes = changes
        self.accepted = False
        self._iid_to_idx: dict[str, int] = {}

        self.title(f"Проверка обновлений глоссария ({len(changes)} изм.)")
        center_toplevel(self, parent, 960, 520)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)
        self.grab_set()

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        new_cnt = sum(1 for c in changes if c.kind == "new")
        upd_cnt = sum(1 for c in changes if c.kind == "update")
        conf_cnt = sum(1 for c in changes if c.kind == "category_conflict")
        header = (
            f"Найдено изменений: {len(changes)}  "
            f"(Новых: {new_cnt}  |  Перезаписей: {upd_cnt}  |  Конфликтов категорий: {conf_cnt})\n"
            "Кликните по строке (или нажмите Пробел), чтобы включить/отключить применение термина."
        )
        ttk.Label(frame, text=header).pack(anchor="w", pady=(0, 8))

        cols = ("apply", "kind", "category", "original", "old_val", "new_val")
        f_tree = ttk.Frame(frame)
        f_tree.pack(fill="both", expand=True, pady=(0, 10))

        self.tree = ttk.Treeview(f_tree, columns=cols, show="headings", selectmode="browse")
        specs = [
            ("apply", "✓", 42, "center"),
            ("kind", "Статус", 115, "center"),
            ("category", "Категория", 145, "w"),
            ("original", "Оригинал", 185, "w"),
            ("old_val", "Было", 195, "w"),
            ("new_val", "Станет", 220, "w"),
        ]
        for col, title, width, anchor in specs:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor=anchor)

        self.tree.tag_configure("new", background=self.colors["diff_new_bg"], foreground=self.colors["fg"])
        self.tree.tag_configure("update", background=self.colors["diff_upd_bg"], foreground=self.colors["fg"])
        self.tree.tag_configure("conflict", background=self.colors["diff_dup_bg"], foreground=self.colors["fg"])

        sb = ttk.Scrollbar(f_tree, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        self.tree.bind("<ButtonRelease-1>", self._on_click)
        self.tree.bind("<space>", self._on_space)

        self._populate()

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="Только новые", command=self._select_only_new).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Выбрать все", command=lambda: self._set_all(True)).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Снять все", command=lambda: self._set_all(False)).pack(side="left")

        ttk.Button(btns, text="Пропустить глоссарий", command=self._cancel).pack(side="right")
        ttk.Button(
            btns, text="✅ Применить выбранные", command=self._accept, style="Success.TButton"
        ).pack(side="right", padx=(0, 8))

        self.protocol("WM_DELETE_WINDOW", self._cancel)

    def _populate(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._iid_to_idx.clear()
        kind_labels = {
            "new": "✨ Новый",
            "update": "⚠ Изменение",
            "category_conflict": "❗ Другая кат.",
        }
        kind_tags = {"new": "new", "update": "update", "category_conflict": "conflict"}
        for idx, ch in enumerate(self.changes):
            mark = "☑" if ch.selected else "☐"
            cat_disp = CATEGORY_MAP.get(ch.category, ch.category)
            if ch.kind == "category_conflict" and ch.existing_category:
                cat_disp = CATEGORY_MAP.get(ch.existing_category, ch.existing_category)
            old_disp = format_value_display(ch.old_value) if ch.old_value is not None else "—"
            new_disp = format_value_display(ch.new_value)
            iid = self.tree.insert(
                "",
                "end",
                values=(mark, kind_labels[ch.kind], cat_disp, ch.original, old_disp, new_disp),
                tags=(kind_tags[ch.kind],),
            )
            self._iid_to_idx[iid] = idx

    def _toggle_iid(self, iid: str) -> None:
        idx = self._iid_to_idx.get(iid)
        if idx is None:
            return
        ch = self.changes[idx]
        ch.selected = not ch.selected
        vals = list(self.tree.item(iid, "values"))
        vals[0] = "☑" if ch.selected else "☐"
        self.tree.item(iid, values=vals)

    def _on_click(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid:
            self._toggle_iid(iid)

    def _on_space(self, _event: tk.Event) -> None:
        sel = self.tree.selection()
        if sel:
            self._toggle_iid(sel[0])

    def _select_only_new(self) -> None:
        for ch in self.changes:
            ch.selected = ch.kind == "new"
        self._populate()

    def _set_all(self, val: bool) -> None:
        for ch in self.changes:
            ch.selected = val
        self._populate()

    def _accept(self) -> None:
        self.accepted = True
        self.destroy()

    def _cancel(self) -> None:
        self.accepted = False
        self.destroy()


# --- 4. QA WARNING DIALOG ---

class QAWarningDialog(tk.Toplevel):
    """Shows QA issues found in translated prose before saving, with 1-click Auto-fix."""

    def __init__(self, parent: tk.Misc, issues: list[QAIssue]):
        super().__init__(parent)
        self.action: str = "cancel"  # "cancel", "autofix", "proceed"
        self.proceed = False
        self.title(f"Проверка качества перевода ({len(issues)} замеч.)")
        center_toplevel(self, parent, 780, 420)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)
        self.grab_set()

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text="QA-проверка обнаружила возможные ошибки ИИ или расхождения с глоссарием:",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        cols = ("sev", "title", "snippet")
        f_tree = ttk.Frame(frame)
        f_tree.pack(fill="both", expand=True, pady=(0, 10))
        tree = ttk.Treeview(f_tree, columns=cols, show="headings")
        tree.heading("sev", text="Тип")
        tree.heading("title", text="Замечание")
        tree.heading("snippet", text="Фрагмент")
        tree.column("sev", width=88, anchor="center")
        tree.column("title", width=330)
        tree.column("snippet", width=320)

        tree.tag_configure("error", background=self.colors["diff_dup_bg"], foreground=self.colors["fg"])
        tree.tag_configure("warning", background=self.colors["diff_upd_bg"], foreground=self.colors["fg"])

        sb = ttk.Scrollbar(f_tree, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)

        for iss in issues:
            lbl = "❗ Ошибка" if iss.severity == "error" else "⚠ Внимание"
            tree.insert("", "end", values=(lbl, iss.title, iss.snippet), tags=(iss.severity,))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(
            btns,
            text="✨ Авто-фикс и проверить снова",
            command=self._do_autofix,
            style="Success.TButton",
        ).pack(side="left")
        ttk.Button(
            btns, text="↩ Вернуться и поправить", command=self.destroy, style="Accent.TButton"
        ).pack(side="right")
        ttk.Button(
            btns, text="Всё равно сохранить", command=self._force_proceed
        ).pack(side="right", padx=(0, 8))

    def _do_autofix(self) -> None:
        self.action = "autofix"
        self.destroy()

    def _force_proceed(self) -> None:
        self.action = "proceed"
        self.proceed = True
        self.destroy()


# --- 5. FILTER PREVIEW DIALOG ---

class FilterPreviewDialog(tk.Toplevel):
    """Shows exactly which glossary terms matched the chapter and by which method."""

    def __init__(self, parent: tk.Misc, result: FilterResult):
        super().__init__(parent)
        self.title("Диагностика умного фильтра терминов")
        center_toplevel(self, parent, 880, 500)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        summary = (
            f"Бэкенд: {result.backend}  |  Время: {result.elapsed_ms:.2f} мс  |  "
            f"Найдено: {result.matched_count} из {result.total_terms}"
        )
        ttk.Label(frame, text=summary, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))

        cols = ("match_type", "category", "original", "translation")
        f_tree = ttk.Frame(frame)
        f_tree.pack(fill="both", expand=True, pady=(0, 10))

        tree = ttk.Treeview(f_tree, columns=cols, show="headings")
        for col, title, w in [
            ("match_type", "Тип совпадения", 145),
            ("category", "Категория", 160),
            ("original", "Оригинал", 230),
            ("translation", "Перевод", 290),
        ]:
            tree.heading(col, text=title)
            tree.column(col, width=w)

        tree.tag_configure("odd", background=self.colors["row_odd"], foreground=self.colors["fg"])
        tree.tag_configure("even", background=self.colors["row_even"], foreground=self.colors["fg"])

        sb = ttk.Scrollbar(f_tree, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)

        sorted_matches = sorted(result.matches, key=lambda m: (m.match_code, m.category, m.original.lower()))
        for idx, m in enumerate(sorted_matches):
            tag = "even" if idx % 2 == 0 else "odd"
            tree.insert(
                "",
                "end",
                values=(
                    m.match_label,
                    CATEGORY_MAP.get(m.category, m.category),
                    m.original,
                    format_value_display(m.value),
                ),
                tags=(tag,),
            )

        ttk.Button(frame, text="Закрыть", command=self.destroy).pack(side="right")


# --- 6. BOOK EXPORT DIALOG (DOCX / FB2 / TXT) ---

class BookExportDialog(tk.Toplevel):
    """Compile selected chapter range into a single DOCX, FB2, or TXT ebook."""

    def __init__(self, parent: tk.Misc, project_dir: str):
        super().__init__(parent)
        self.project_dir = project_dir
        self.title("Сборка книги из глав")
        center_toplevel(self, parent, 480, 340)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)
        self.grab_set()

        nums = list_chapter_numbers(project_dir)
        min_c = nums[0] if nums else 1
        max_c = nums[-1] if nums else 1

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Название книги:").pack(anchor="w")
        self.ent_title = ttk.Entry(frame)
        self.ent_title.pack(fill="x", pady=(2, 8))
        self.ent_title.insert(0, os.path.basename(project_dir))
        setup_rus_hotkeys(self.ent_title)

        ttk.Label(frame, text="Автор (опционально):").pack(anchor="w")
        self.ent_author = ttk.Entry(frame)
        self.ent_author.pack(fill="x", pady=(2, 10))
        setup_rus_hotkeys(self.ent_author)

        f_range = ttk.Frame(frame)
        f_range.pack(fill="x", pady=(0, 10))
        ttk.Label(f_range, text="Главы с:").pack(side="left")
        self.ent_start = ttk.Entry(f_range, width=8, justify="center")
        self.ent_start.pack(side="left", padx=(6, 12))
        self.ent_start.insert(0, str(min_c))

        ttk.Label(f_range, text="по:").pack(side="left")
        self.ent_end = ttk.Entry(f_range, width=8, justify="center")
        self.ent_end.pack(side="left", padx=(6, 12))
        self.ent_end.insert(0, str(max_c))

        ttk.Label(f_range, text=f"(всего глав: {len(nums)})", style="Muted.TLabel").pack(side="left")

        ttk.Label(frame, text="Формат книги:").pack(anchor="w")
        formats = [
            "EPUB (iPhone, Android, Kindle, Calibre)",
            "FB2 (AlReader, Moon+ Reader, читалки)",
            "TXT (единый текст)",
        ]
        if HAS_DOCX:
            formats.insert(0, "DOCX (Word с титульным листом)")
        self.cb_fmt = ttk.Combobox(frame, values=formats, state="readonly")
        self.cb_fmt.current(0)
        self.cb_fmt.pack(fill="x", pady=(2, 16))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="Отмена", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="📖 Собрать книгу", command=self._export, style="Success.TButton").pack(
            side="right", padx=(0, 8)
        )

    def _export(self) -> None:
        try:
            start_c = int(self.ent_start.get().strip())
            end_c = int(self.ent_end.get().strip())
        except ValueError:
            messagebox.showerror("Ошибка", "Номера глав должны быть целыми числами.", parent=self)
            return

        title = self.ent_title.get().strip() or os.path.basename(self.project_dir)
        author = self.ent_author.get().strip()
        fmt = self.cb_fmt.get()

        if fmt.startswith("DOCX"):
            ext, ftypes = ".docx", [("Word Document", "*.docx")]
        elif fmt.startswith("EPUB"):
            ext, ftypes = ".epub", [("EPUB Ebook", "*.epub")]
        elif fmt.startswith("FB2"):
            ext, ftypes = ".fb2", [("FictionBook 2.0", "*.fb2")]
        else:
            ext, ftypes = ".txt", [("Text File", "*.txt")]

        safe_name = "".join(c for c in title if c not in r'\/:*?"<>|').strip() or "book"
        out_path = filedialog.asksaveasfilename(
            parent=self,
            title="Сохранить книгу",
            defaultextension=ext,
            filetypes=ftypes,
            initialfile=f"{safe_name}_ch{start_c}-{end_c}{ext}",
        )
        if not out_path:
            return

        try:
            if ext == ".docx":
                cnt = export_book_docx(
                    self.project_dir, out_path, book_title=title, author=author, start_chap=start_c, end_chap=end_c
                )
            elif ext == ".epub":
                cnt = export_book_epub(
                    self.project_dir, out_path, book_title=title, author=author, start_chap=start_c, end_chap=end_c
                )
            elif ext == ".fb2":
                cnt = export_book_fb2(
                    self.project_dir, out_path, book_title=title, author=author, start_chap=start_c, end_chap=end_c
                )
            else:
                cnt = export_book_txt(
                    self.project_dir, out_path, book_title=title, author=author, start_chap=start_c, end_chap=end_c
                )
            messagebox.showinfo(
                "Книга собрана!",
                f"Успешно объединено глав: {cnt}\nФайл: {out_path}",
                parent=self,
            )
            self.destroy()
        except Exception as exc:
            messagebox.showerror("Ошибка сборки", str(exc), parent=self)


# --- 7. CHAPTERS MANAGER DIALOG ---

class ChaptersManagerDialog(tk.Toplevel):
    """Browse, edit (with DOCX rebuild), delete, and compile chapters into a book."""

    def __init__(self, parent: tk.Misc, project_dir: str, on_changed: Callable[[], None] | None = None):
        super().__init__(parent)
        self.project_dir = project_dir
        self.on_changed = on_changed
        self.title(f"Сохранённые главы — {os.path.basename(project_dir)}")
        center_toplevel(self, parent, 780, 480)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        cols = ("chapter", "chars", "docx", "modified")
        f_tree = ttk.Frame(frame)
        f_tree.pack(fill="both", expand=True, pady=(0, 10))

        self.tree = ttk.Treeview(f_tree, columns=cols, show="headings", selectmode="browse")
        for col, title, w, anc in [
            ("chapter", "Глава", 110, "center"),
            ("chars", "Символов", 120, "e"),
            ("docx", "DOCX", 90, "center"),
            ("modified", "Изменена", 190, "center"),
        ]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=w, anchor=anc)

        sb = ttk.Scrollbar(f_tree, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        self.tree.bind("<Double-1>", lambda e: self.open_selected())

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="📝 Редактировать", command=self.open_selected, style="Accent.TButton").pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(
            btns, text="📖 Собрать книгу (DOCX/EPUB/FB2)", command=self.open_book_export, style="Success.TButton"
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            btns, text="🔍 Поиск по главам", command=self.open_global_search
        ).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="🗑 Удалить", command=self.delete_selected, style="Danger.TButton").pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(
            btns,
            text="📂 Папка",
            command=lambda: open_path_in_os(get_translations_dir(self.project_dir)),
        ).pack(side="left")
        ttk.Button(btns, text="Закрыть", command=self.destroy).pack(side="right")

        self.refresh()

    def refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        out_dir = get_translations_dir(self.project_dir)
        for num in reversed(list_chapter_numbers(self.project_dir)):
            raw_path = os.path.join(out_dir, f"Chapter_{num}_raw.txt")
            docx_path = os.path.join(out_dir, f"Chapter_{num}.docx")
            chars_str = "—"
            mtime_str = "—"
            if os.path.isfile(raw_path):
                try:
                    with open(raw_path, "r", encoding="utf-8") as f:
                        chars_str = f"{len(f.read()):,}"
                    mtime_str = datetime.fromtimestamp(os.path.getmtime(raw_path)).strftime("%Y-%m-%d %H:%M")
                except OSError:
                    pass
            has_docx = "✅" if os.path.isfile(docx_path) else "—"
            self.tree.insert("", "end", iid=str(num), values=(f"Глава {num}", chars_str, has_docx, mtime_str))

    def _selected_num(self) -> int | None:
        sel = self.tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except ValueError:
            return None

    def open_selected(self) -> None:
        num = self._selected_num()
        if num is None:
            return
        out_dir = get_translations_dir(self.project_dir)
        raw_path = os.path.join(out_dir, f"Chapter_{num}_raw.txt")
        docx_path = os.path.join(out_dir, f"Chapter_{num}.docx")
        TextFileEditor(
            self,
            raw_path,
            title=f"Глава {num}",
            docx_output_path=docx_path,
            on_saved=self.refresh,
        )

    def open_book_export(self) -> None:
        BookExportDialog(self, self.project_dir)

    def open_global_search(self) -> None:
        GlobalSearchDialog(self, self.project_dir)

    def delete_selected(self) -> None:
        num = self._selected_num()
        if num is None:
            return
        if not messagebox.askyesno("Удалить главу?", f"Удалить файлы главы {num}?", parent=self):
            return
        delete_chapter_files(self.project_dir, num)
        self.refresh()
        if self.on_changed:
            self.on_changed()


# --- 8. LOCAL ZIP AUTO-UPDATE DIALOG ---

class UpdateDialog(tk.Toplevel):
    """Detect update ZIP in Downloads or pick one manually, then apply & restart safely."""

    def __init__(self, parent: tk.Misc, candidate: UpdateCandidate | None = None, on_restart: Callable[[], None] | None = None):
        super().__init__(parent)
        self.candidate = candidate
        self.on_restart = on_restart

        self.title("Обновление AI Novel Translator")
        center_toplevel(self, parent, 620, 440)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)
        self.grab_set()

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text=f"Текущая версия: v{APP_VERSION}   |   Папка Загрузки: {get_downloads_dir()}",
            style="Muted.TLabel",
            wraplength=580,
        ).pack(anchor="w", pady=(0, 8))

        self.lbl_status = ttk.Label(frame, text="", font=("Segoe UI", 10, "bold"), wraplength=580)
        self.lbl_status.pack(anchor="w", pady=(0, 8))

        self.txt_notes = scrolledtext.ScrolledText(frame, height=11, font=("Segoe UI", 9), wrap=tk.WORD)
        self.txt_notes.pack(fill="both", expand=True, pady=(0, 10))
        style_text_widget(self.txt_notes, self.colors)

        ttk.Label(
            frame,
            text="🔒 Ваши проекты (projects/), настройки (settings.json) и глобальный промпт НЕ затрагиваются.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(0, 10))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="🔍 Сканировать Загрузки", command=self._rescan).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="📂 Выбрать ZIP вручную...", command=self._pick_zip).pack(side="left")

        ttk.Button(btns, text="Закрыть", command=self.destroy).pack(side="right")
        self.btn_ignore = ttk.Button(btns, text="Пропустить", command=self._ignore_candidate)
        self.btn_ignore.pack(side="right", padx=(0, 6))
        self.btn_install = ttk.Button(
            btns,
            text="⬆ Установить и перезапустить",
            command=self._install,
            style="Success.TButton",
        )
        self.btn_install.pack(side="right", padx=(0, 6))

        if self.candidate is None:
            self.candidate = scan_downloads_for_update()
        self._render_candidate()

    def _render_candidate(self) -> None:
        self.txt_notes.configure(state="normal")
        self.txt_notes.delete("1.0", tk.END)

        if self.candidate is None:
            self.lbl_status.config(text="Новых архивов обновления в папке «Загрузки» не найдено.")
            self.txt_notes.insert(
                "1.0",
                "Как обновляться в 1 клик:\n"
                "1. Скачайте новый архив (например, ai_novel_translator_v15.zip) в папку «Загрузки».\n"
                "2. При следующем запуске (или по кнопке «⬆ Обновить») программа сама найдёт его.\n"
                "3. Нажмите «Установить и перезапустить» — весь код обновится автоматически, "
                "а все проекты и настройки останутся на месте!\n\n"
                "Вы также можете выбрать любой .zip архив вручную кнопкой «Выбрать ZIP вручную...».",
            )
            self.btn_install.config(state="disabled")
            self.btn_ignore.config(state="disabled")
        else:
            c = self.candidate
            mtime_str = datetime.fromtimestamp(c.mtime).strftime("%Y-%m-%d %H:%M")
            badge = "НОВАЯ ВЕРСИЯ" if c.is_newer else "АРХИВ ОБНОВЛЕНИЯ"
            self.lbl_status.config(
                text=f"✨ {badge}: v{c.version}  ({os.path.basename(c.zip_path)})"
            )
            lines = [
                f"Файл: {c.zip_path}",
                f"Дата: {mtime_str}  |  Файлов к обновлению: {c.file_count}",
                "",
            ]
            if c.changelog:
                lines.append("Что нового:")
                for item in c.changelog:
                    lines.append(f"  • {item}")
            else:
                lines.append("Список изменений не указан в архиве.")
            self.txt_notes.insert("1.0", "\n".join(lines))
            self.btn_install.config(state="normal")
            self.btn_ignore.config(state="normal")

        self.txt_notes.configure(state="disabled")

    def _rescan(self) -> None:
        # Temporarily clear ignored sha so user can see skipped archives when manually clicking scan
        settings.set("ignored_update_sha", "")
        self.candidate = scan_downloads_for_update()
        self._render_candidate()

    def _pick_zip(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Выберите архив обновления AI Novel Translator (.zip)",
            initialdir=get_downloads_dir(),
            filetypes=[("ZIP архивы", "*.zip")],
        )
        if not path:
            return
        cand = inspect_update_zip(path)
        if cand is None:
            messagebox.showerror(
                "Неподходящий архив",
                "В выбранном ZIP не найдена папка app/ программы AI Novel Translator.",
                parent=self,
            )
            return
        self.candidate = cand
        self._render_candidate()

    def _ignore_candidate(self) -> None:
        if self.candidate:
            settings.set("ignored_update_sha", self.candidate.sha256)
        self.destroy()

    def _install(self) -> None:
        if not self.candidate:
            return
        try:
            res = apply_update_zip(self.candidate.zip_path)
            msg = (
                f"Обновление до v{res.new_version} успешно установлено!\n"
                f"Обновлено файлов: {res.applied_files}\n"
                f"Резервная копия старого кода: {os.path.basename(res.backup_dir)}"
            )
            if res.cpp_changed:
                if messagebox.askyesno(
                    "Обновился C++ движок",
                    msg + "\n\nИзменился исходник glossary_filter.cpp. Запустить пересборку DLL сейчас?",
                    parent=self,
                ):
                    trigger_cpp_rebuild()
            else:
                messagebox.showinfo("Обновление установлено", msg + "\n\nПриложение сейчас перезапустится.", parent=self)

            restart_application()
            if self.on_restart:
                self.on_restart()
            else:
                self.master.destroy()
        except Exception as exc:
            messagebox.showerror("Ошибка обновления", str(exc), parent=self)


# --- 9. OPTIONAL LLM API SETTINGS DIALOG ---

API_PRESETS = {
    "OpenAI": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "DeepSeek": ("https://api.deepseek.com/v1", "deepseek-chat"),
    "OpenRouter": ("https://openrouter.ai/api/v1", "google/gemini-2.5-pro"),
    "Google Gemini (OpenAI-compat)": (
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-2.5-flash",
    ),
    "Локальный Ollama": ("http://localhost:11434/v1", "qwen2.5:14b"),
}


class APISettingsDialog(tk.Toplevel):
    """Settings for optional direct LLM translation via OpenAI-compatible endpoints."""

    def __init__(self, parent: tk.Misc):
        super().__init__(parent)
        self.title("Настройки LLM API (опционально)")
        center_toplevel(self, parent, 560, 410)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)
        self.grab_set()

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text="Работает с любым OpenAI-совместимым API. Если переводите через браузер — можно не заполнять.",
            style="Muted.TLabel",
            wraplength=510,
        ).pack(anchor="w", pady=(0, 10))

        f_pre = ttk.Frame(frame)
        f_pre.pack(fill="x", pady=(0, 10))
        ttk.Label(f_pre, text="Пресет:").pack(side="left", padx=(0, 6))
        self.cb_preset = ttk.Combobox(f_pre, values=list(API_PRESETS.keys()), state="readonly", width=30)
        self.cb_preset.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(f_pre, text="Подставить", command=self._apply_preset).pack(side="left")

        ttk.Label(frame, text="Base URL:").pack(anchor="w")
        self.ent_url = ttk.Entry(frame)
        self.ent_url.pack(fill="x", pady=(2, 8))
        self.ent_url.insert(0, settings.get("api_base_url", ""))
        setup_rus_hotkeys(self.ent_url)

        ttk.Label(frame, text="API Key:").pack(anchor="w")
        f_key = ttk.Frame(frame)
        f_key.pack(fill="x", pady=(2, 8))
        self.ent_key = ttk.Entry(f_key, show="•")
        self.ent_key.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.ent_key.insert(0, settings.get("api_key", ""))
        setup_rus_hotkeys(self.ent_key)
        self._show_key = False
        self.btn_eye = ttk.Button(f_key, text="👁", width=3, command=self._toggle_key)
        self.btn_eye.pack(side="left")

        ttk.Label(frame, text="Модель:").pack(anchor="w")
        self.ent_model = ttk.Entry(frame)
        self.ent_model.pack(fill="x", pady=(2, 8))
        self.ent_model.insert(0, settings.get("api_model", ""))
        setup_rus_hotkeys(self.ent_model)

        f_num = ttk.Frame(frame)
        f_num.pack(fill="x", pady=(4, 14))
        ttk.Label(f_num, text="Temperature:").pack(side="left")
        self.ent_temp = ttk.Entry(f_num, width=8)
        self.ent_temp.pack(side="left", padx=(6, 18))
        self.ent_temp.insert(0, str(settings.get("api_temperature", 0.4)))

        ttk.Label(f_num, text="Timeout (сек):").pack(side="left")
        self.ent_timeout = ttk.Entry(f_num, width=8)
        self.ent_timeout.pack(side="left", padx=(6, 0))
        self.ent_timeout.insert(0, str(settings.get("api_timeout", 180)))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="Отмена", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="💾 Сохранить", command=self._save, style="Success.TButton").pack(
            side="right", padx=(0, 8)
        )

    def _apply_preset(self) -> None:
        key = self.cb_preset.get()
        if key not in API_PRESETS:
            return
        url, model = API_PRESETS[key]
        self.ent_url.delete(0, tk.END)
        self.ent_url.insert(0, url)
        self.ent_model.delete(0, tk.END)
        self.ent_model.insert(0, model)

    def _toggle_key(self) -> None:
        self._show_key = not self._show_key
        self.ent_key.config(show="" if self._show_key else "•")

    def _save(self) -> None:
        try:
            temp = float(self.ent_temp.get().strip().replace(",", "."))
            timeout = max(10, int(self.ent_timeout.get().strip()))
        except ValueError:
            messagebox.showerror("Ошибка", "Temperature должна быть числом, а Timeout — целым числом.", parent=self)
            return

        settings.update(
            {
                "api_base_url": self.ent_url.get().strip(),
                "api_key": self.ent_key.get().strip(),
                "api_model": self.ent_model.get().strip(),
                "api_temperature": temp,
                "api_timeout": timeout,
            }
        )
        self.destroy()


# --- 10. GLOBAL SEARCH ACROSS ALL TRANSLATED CHAPTERS ---

class GlobalSearchDialog(tk.Toplevel):
    """Full-text / regex search across all saved chapters with 1-click jump to line."""

    def __init__(self, parent: tk.Misc, project_dir: str):
        super().__init__(parent)
        self.project_dir = project_dir
        self._matches = []

        self.title(f"Поиск по главам — {os.path.basename(project_dir)}")
        center_toplevel(self, parent, 860, 520)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        f_top = ttk.Frame(frame)
        f_top.pack(fill="x", pady=(0, 8))

        ttk.Label(f_top, text="🔍 Найти:").pack(side="left")
        self.ent_q = ttk.Entry(f_top, font=("Segoe UI", 10))
        self.ent_q.pack(side="left", fill="x", expand=True, padx=(6, 8))
        setup_rus_hotkeys(self.ent_q)
        self.ent_q.bind("<Return>", lambda e: self.run_search())

        self.var_case = tk.BooleanVar(value=False)
        self.var_regex = tk.BooleanVar(value=False)
        ttk.Checkbutton(f_top, text="Регистр", variable=self.var_case).pack(side="left", padx=(0, 6))
        ttk.Checkbutton(f_top, text="Regex", variable=self.var_regex).pack(side="left", padx=(0, 8))
        ttk.Button(f_top, text="Искать", command=self.run_search, style="Accent.TButton").pack(side="left")

        f_tree = ttk.Frame(frame)
        f_tree.pack(fill="both", expand=True, pady=(0, 8))

        cols = ("chapter", "line", "snippet")
        self.tree = ttk.Treeview(f_tree, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("chapter", text="Глава")
        self.tree.heading("line", text="Строка")
        self.tree.heading("snippet", text="Контекст")
        self.tree.column("chapter", width=95, anchor="center")
        self.tree.column("line", width=75, anchor="center")
        self.tree.column("snippet", width=640)

        self.tree.tag_configure("odd", background=self.colors["row_odd"], foreground=self.colors["fg"])
        self.tree.tag_configure("even", background=self.colors["row_even"], foreground=self.colors["fg"])

        sb = ttk.Scrollbar(f_tree, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        self.tree.bind("<Double-1>", lambda e: self.open_selected())

        f_bot = ttk.Frame(frame)
        f_bot.pack(fill="x")
        self.lbl_info = ttk.Label(
            f_bot, text="Введите запрос и нажмите Enter. Двойной клик откроет главу на нужной строке.", style="Muted.TLabel"
        )
        self.lbl_info.pack(side="left")
        ttk.Button(f_bot, text="Закрыть", command=self.destroy).pack(side="right")
        ttk.Button(f_bot, text="📝 Открыть главу", command=self.open_selected, style="Success.TButton").pack(
            side="right", padx=(0, 6)
        )

        self.ent_q.focus_set()

    def run_search(self) -> None:
        q = self.ent_q.get().strip()
        if not q:
            return
        self.tree.delete(*self.tree.get_children())
        try:
            self._matches = search_across_chapters(
                self.project_dir,
                q,
                case_sensitive=bool(self.var_case.get()),
                use_regex=bool(self.var_regex.get()),
            )
        except Exception as exc:
            messagebox.showerror("Ошибка поиска", str(exc), parent=self)
            return

        for idx, m in enumerate(self._matches):
            tag = "even" if idx % 2 == 0 else "odd"
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(f"Глава {m.chapter_num}", m.line_num, m.snippet),
                tags=(tag,),
            )
        self.lbl_info.config(text=f"Найдено совпадений: {len(self._matches)}")

    def open_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        m = self._matches[idx]
        out_dir = get_translations_dir(self.project_dir)
        docx_path = os.path.join(out_dir, f"Chapter_{m.chapter_num}.docx")
        TextFileEditor(
            self,
            m.filepath,
            title=f"Глава {m.chapter_num}",
            docx_output_path=docx_path,
            jump_to_line=m.line_num,
        )


# --- 11. BATCH CHAPTER QUEUE DIALOG ---

class BatchQueueDialog(tk.Toplevel):
    """Manage a queue of raw chapters for clipboard conveyor or automated API batch translation."""

    def __init__(
        self,
        parent: tk.Misc,
        queue: list[QueueItem],
        var_conveyor: tk.BooleanVar,
        on_load_next: Callable[[], None],
        on_run_api_batch: Callable[[], None],
        on_changed: Callable[[], None],
    ):
        super().__init__(parent)
        self.queue = queue
        self.var_conveyor = var_conveyor
        self.on_load_next = on_load_next
        self.on_run_api_batch = on_run_api_batch
        self.on_changed = on_changed

        self.title("Очередь глав (Batch Queue)")
        center_toplevel(self, parent, 780, 480)
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.transient(parent)

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        f_top = ttk.Frame(frame)
        f_top.pack(fill="x", pady=(0, 8))
        ttk.Button(f_top, text="📂 Добавить .txt файлы...", command=self.add_files, style="Accent.TButton").pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(f_top, text="📚 Нарезать один .txt по главам...", command=self.split_book_file).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(f_top, text="🗑 Удалить выбр.", command=self.remove_selected).pack(side="left", padx=(0, 6))
        ttk.Button(f_top, text="🧹 Очистить всю", command=self.clear_all).pack(side="left")

        f_tree = ttk.Frame(frame)
        f_tree.pack(fill="both", expand=True, pady=(0, 8))

        cols = ("idx", "label", "chars", "status")
        self.tree = ttk.Treeview(f_tree, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("idx", text="#")
        self.tree.heading("label", text="Файл / Заголовок главы")
        self.tree.heading("chars", text="Символов")
        self.tree.heading("status", text="Статус")
        self.tree.column("idx", width=48, anchor="center")
        self.tree.column("label", width=430)
        self.tree.column("chars", width=105, anchor="e")
        self.tree.column("status", width=115, anchor="center")

        sb = ttk.Scrollbar(f_tree, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        ttk.Checkbutton(
            frame,
            text="⚡ Авто-конвейер (буфер обмена): после сохранения главы сама загружать следующую, копировать промпт и ждать ответ",
            variable=self.var_conveyor,
        ).pack(anchor="w", pady=(0, 10))

        f_bot = ttk.Frame(frame)
        f_bot.pack(fill="x")
        ttk.Button(
            f_bot,
            text="➡ Загрузить следующую в RAW",
            command=self._load_next_and_close,
            style="Accent.TButton",
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            f_bot,
            text="🤖 Перевести всю очередь через API",
            command=self._run_api_and_close,
            style="Success.TButton",
        ).pack(side="left")
        ttk.Button(f_bot, text="Закрыть", command=self.destroy).pack(side="right")

        self.refresh()

    def refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for idx, item in enumerate(self.queue, start=1):
            self.tree.insert(
                "",
                "end",
                iid=str(idx - 1),
                values=(idx, item.label, f"{len(item.raw_text):,}", item.status),
            )
        self.on_changed()

    def add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self,
            title="Выберите .txt файлы глав",
            filetypes=[("Текстовые файлы", "*.txt"), ("Все файлы", "*.*")],
        )
        if not paths:
            return
        added = load_queue_from_files(list(paths))
        self.queue.extend(added)
        self.refresh()

    def split_book_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Выберите .txt файл с несколькими главами",
            filetypes=[("Текстовые файлы", "*.txt"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                content = f.read()
            items = split_book_text_into_chapters(content)
            self.queue.extend(items)
            self.refresh()
            messagebox.showinfo("Готово", f"Добавлено глав в очередь: {len(items)}", parent=self)
        except Exception as exc:
            messagebox.showerror("Ошибка чтения", str(exc), parent=self)

    def remove_selected(self) -> None:
        sel = [int(i) for i in self.tree.selection()]
        if not sel:
            return
        for idx in sorted(sel, reverse=True):
            if 0 <= idx < len(self.queue):
                self.queue.pop(idx)
        self.refresh()

    def clear_all(self) -> None:
        self.queue.clear()
        self.refresh()

    def _load_next_and_close(self) -> None:
        self.destroy()
        self.on_load_next()

    def _run_api_and_close(self) -> None:
        self.destroy()
        self.on_run_api_batch()

