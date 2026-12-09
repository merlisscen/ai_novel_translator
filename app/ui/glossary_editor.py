"""Enhanced Glossary Editor with notes, category filters, sorting, debounced search, context menu, CSV I/O, and backups."""

from __future__ import annotations

import os
import shutil
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
from typing import Any

from ..config import (
    CATEGORY_MAP,
    GENDER_UI_MAP,
    REV_CATEGORY_MAP,
    REV_GENDER_UI_MAP,
    settings,
)
from ..glossary_manager import (
    backup_glossary,
    build_glossary_value,
    diagnose_glossary,
    export_glossary_csv,
    import_glossary_csv,
    list_glossary_backups,
    load_glossary,
    parse_glossary_full,
    save_glossary,
)
from .utils import center_toplevel, current_colors, setup_rus_hotkeys

FILTER_ALL = "Все категории"
FILTER_MISSING_GENDER = "⚠ Персонажи без пола"
FILTER_DUPLICATES = "⚠ Дубликаты ключей"
FILTER_WITH_NOTES = "💬 С примечаниями"
FILTER_WITH_ALIASES = "🔗 С алиасами"


class GlossaryEditor(tk.Toplevel):
    def __init__(self, parent: tk.Misc, project_path: str):
        super().__init__(parent)
        self.project_path = project_path
        self.glossary_data: dict[str, dict[str, Any]] = {}

        self._search_after_id: str | None = None
        self._sort_col: str = "category"
        self._sort_desc: bool = False
        self._row_meta: dict[str, tuple[str, str]] = {}

        self.var_search = tk.StringVar()
        self.var_search.trace_add("write", self._schedule_search)
        self.var_cat_filter = tk.StringVar(value=FILTER_ALL)

        self.title(f"Редактор Глоссария — {os.path.basename(project_path)}")
        self.geometry(settings.get("glossary_geometry", "1300x760"))

        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])

        self._setup_ui()
        self._setup_context_menu()
        self.load_from_file()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def refresh_theme(self) -> None:
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        self.tree.tag_configure("odd", background=self.colors["row_odd"], foreground=self.colors["fg"])
        self.tree.tag_configure("even", background=self.colors["row_even"], foreground=self.colors["fg"])
        self.tree.tag_configure("warn", background=self.colors["diff_upd_bg"], foreground=self.colors["fg"])

    def on_close(self) -> None:
        if self._search_after_id:
            try:
                self.after_cancel(self._search_after_id)
            except tk.TclError:
                pass
        settings.set("glossary_geometry", self.geometry())
        self.destroy()

    def _setup_ui(self) -> None:
        main_frame = ttk.Frame(self, padding=10)
        main_frame.pack(fill="both", expand=True)

        toolbar = ttk.Frame(main_frame)
        toolbar.pack(fill="x", pady=(0, 8))

        ttk.Button(toolbar, text="📥 Импорт CSV", command=self.import_csv).pack(side="left", padx=(0, 5))
        ttk.Button(toolbar, text="📤 Экспорт CSV", command=self.export_csv).pack(side="left", padx=(0, 5))
        ttk.Button(toolbar, text="🩺 Диагностика", command=self.show_diagnostics).pack(side="left", padx=(0, 5))
        ttk.Button(toolbar, text="⏪ Восстановить бэкап", command=self.open_backup_restore).pack(side="left", padx=(0, 5))
        ttk.Button(toolbar, text="🔄 Обновить с диска", command=self.load_from_file).pack(side="right")

        content = ttk.Frame(main_frame)
        content.pack(fill="both", expand=True)

        # Left side: search + filter + tree
        frame_list = ttk.Frame(content)
        frame_list.pack(side="left", fill="both", expand=True, padx=(0, 10))

        f_search = ttk.Frame(frame_list)
        f_search.pack(fill="x", pady=(0, 6))

        ttk.Label(f_search, text="🔍 Поиск:").pack(side="left")
        entry_search = ttk.Entry(f_search, textvariable=self.var_search)
        entry_search.pack(side="left", fill="x", expand=True, padx=(5, 8))
        setup_rus_hotkeys(entry_search)

        ttk.Label(f_search, text="Фильтр:").pack(side="left")
        filter_values = [
            FILTER_ALL,
            *CATEGORY_MAP.values(),
            FILTER_MISSING_GENDER,
            FILTER_DUPLICATES,
            FILTER_WITH_NOTES,
            FILTER_WITH_ALIASES,
        ]
        self.cb_filter = ttk.Combobox(
            f_search, textvariable=self.var_cat_filter, values=filter_values, state="readonly", width=24
        )
        self.cb_filter.pack(side="left", padx=(5, 0))
        self.cb_filter.bind("<<ComboboxSelected>>", lambda e: self.refresh_tree())

        f_tree = ttk.Frame(frame_list)
        f_tree.pack(fill="both", expand=True)

        columns = ("category", "original", "translation", "gender", "aliases", "note")
        self.tree = ttk.Treeview(f_tree, columns=columns, show="headings", selectmode="extended")

        headers = {
            "category": ("Категория", 135, "w"),
            "original": ("Оригинал (Ключ)", 185, "w"),
            "translation": ("Перевод", 205, "w"),
            "gender": ("Пол", 75, "center"),
            "aliases": ("Алиасы", 150, "w"),
            "note": ("Примечание", 165, "w"),
        }
        for col, (text, width, anchor) in headers.items():
            self.tree.heading(col, text=text, command=lambda c=col: self._sort_by(c))
            self.tree.column(col, width=width, anchor=anchor)

        self.tree.tag_configure("odd", background=self.colors["row_odd"], foreground=self.colors["fg"])
        self.tree.tag_configure("even", background=self.colors["row_even"], foreground=self.colors["fg"])
        self.tree.tag_configure("warn", background=self.colors["diff_upd_bg"], foreground=self.colors["fg"])

        scrollbar = ttk.Scrollbar(f_tree, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        self.lbl_stats = ttk.Label(frame_list, text="Всего ключей: 0", style="Muted.TLabel")
        self.lbl_stats.pack(anchor="w", pady=(5, 0))

        self.tree.bind("<<TreeviewSelect>>", self.on_tree_select)
        self.tree.bind("<Delete>", lambda e: self.delete_term())
        self.tree.bind("<Button-3>", self._show_context_menu)

        # Right side: editor form
        frame_edit = ttk.LabelFrame(content, text=" Редактирование термина ", padding=14)
        frame_edit.pack(side="right", fill="y", ipadx=4)

        ttk.Label(frame_edit, text="Категория:").pack(anchor="w", pady=(0, 2))
        self.cb_category = ttk.Combobox(
            frame_edit, values=list(CATEGORY_MAP.values()), state="readonly", width=34
        )
        self.cb_category.current(0)
        self.cb_category.pack(fill="x", pady=(0, 10))

        ttk.Label(frame_edit, text="Оригинал (Ключ):").pack(anchor="w", pady=(0, 2))
        self.ent_orig = ttk.Entry(frame_edit, width=34, font=("Segoe UI", 10))
        self.ent_orig.pack(fill="x", pady=(0, 10))
        setup_rus_hotkeys(self.ent_orig)

        ttk.Label(frame_edit, text="Перевод:").pack(anchor="w", pady=(0, 2))
        self.ent_trans = ttk.Entry(frame_edit, width=34, font=("Segoe UI", 10))
        self.ent_trans.pack(fill="x", pady=(0, 10))
        setup_rus_hotkeys(self.ent_trans)
        self.ent_trans.bind("<Return>", lambda e: self._smart_enter_save())

        ttk.Label(frame_edit, text="Пол / Род (для ИИ):").pack(anchor="w", pady=(0, 2))
        self.cb_gender = ttk.Combobox(
            frame_edit, values=list(GENDER_UI_MAP.keys()), state="readonly", width=34
        )
        self.cb_gender.set("-")
        self.cb_gender.pack(fill="x", pady=(0, 10))

        ttk.Label(frame_edit, text="Алиасы (через запятую, опц.):").pack(anchor="w", pady=(0, 2))
        self.ent_aliases = ttk.Entry(frame_edit, width=34, font=("Segoe UI", 9))
        self.ent_aliases.pack(fill="x", pady=(0, 2))
        setup_rus_hotkeys(self.ent_aliases)
        self.ent_aliases.bind("<Return>", lambda e: self._smart_enter_save())
        ttk.Label(
            frame_edit,
            text="Напр.: «진우, 성 헌터» — ищутся фильтром",
            style="Muted.TLabel",
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(0, 8))

        ttk.Label(frame_edit, text="Примечание / Контекст (опц.):").pack(anchor="w", pady=(0, 2))
        self.ent_note = ttk.Entry(frame_edit, width=34, font=("Segoe UI", 9))
        self.ent_note.pack(fill="x", pady=(0, 4))
        setup_rus_hotkeys(self.ent_note)
        self.ent_note.bind("<Return>", lambda e: self._smart_enter_save())
        ttk.Label(
            frame_edit,
            text="Напр.: «ГГ, говорит кратко» или «пассивный навык»",
            style="Muted.TLabel",
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(0, 10))

        ttk.Separator(frame_edit, orient="horizontal").pack(fill="x", pady=8)
        ttk.Button(
            frame_edit,
            text="✅ Применить к выбранному",
            command=self.update_selected_term,
            style="Success.TButton",
        ).pack(fill="x", pady=4)
        ttk.Button(
            frame_edit,
            text="✨ Добавить новый термин",
            command=self.add_new_term,
            style="Accent.TButton",
        ).pack(fill="x", pady=4)
        ttk.Button(frame_edit, text="🧹 Очистить поля", command=self._clear_form).pack(fill="x", pady=4)

        ttk.Separator(frame_edit, orient="horizontal").pack(fill="x", pady=12)
        ttk.Button(
            frame_edit,
            text="🗑 Удалить выбранные (Del)",
            command=self.delete_term,
            style="Danger.TButton",
        ).pack(fill="x", pady=4)

        ttk.Label(
            frame_edit,
            text="Совет: ПКМ по строке — быстрая\nсмена пола или категории.",
            style="Muted.TLabel",
            font=("Segoe UI", 8),
            justify="center",
        ).pack(side="bottom", pady=(10, 0))

    def _setup_context_menu(self) -> None:
        self.ctx_menu = tk.Menu(self, tearoff=0)
        gender_menu = tk.Menu(self.ctx_menu, tearoff=0)
        for label, code in GENDER_UI_MAP.items():
            gender_menu.add_command(
                label=label, command=lambda c=code: self._bulk_set_gender(c)
            )
        self.ctx_menu.add_cascade(label="Установить пол", menu=gender_menu)

        cat_menu = tk.Menu(self.ctx_menu, tearoff=0)
        for cat_key, cat_disp in CATEGORY_MAP.items():
            cat_menu.add_command(
                label=cat_disp, command=lambda ck=cat_key: self._bulk_move_category(ck)
            )
        self.ctx_menu.add_cascade(label="Перенести в категорию", menu=cat_menu)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="Копировать оригинал", command=lambda: self._copy_selected(0))
        self.ctx_menu.add_command(label="Копировать перевод", command=lambda: self._copy_selected(1))
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="🗑 Удалить выбранные", command=self.delete_term)

    def _show_context_menu(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid:
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
                self.on_tree_select()
            try:
                self.ctx_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.ctx_menu.grab_release()

    def _bulk_set_gender(self, g_code: str) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        for iid in selected:
            meta = self._row_meta.get(iid)
            if not meta:
                continue
            cat_key, orig = meta
            if cat_key in self.glossary_data and orig in self.glossary_data[cat_key]:
                t, _old_g, n, a = parse_glossary_full(self.glossary_data[cat_key][orig])
                self.glossary_data[cat_key][orig] = build_glossary_value(t, g_code, n, a)
        self._save_to_disk()
        self.refresh_tree()

    def _bulk_move_category(self, target_cat: str) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        for iid in selected:
            meta = self._row_meta.get(iid)
            if not meta:
                continue
            old_cat, orig = meta
            if old_cat == target_cat:
                continue
            if old_cat in self.glossary_data and orig in self.glossary_data[old_cat]:
                val = self.glossary_data[old_cat].pop(orig)
                self.glossary_data.setdefault(target_cat, {})[orig] = val
        self._save_to_disk()
        self.refresh_tree()

    def _copy_selected(self, mode: int) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        meta = self._row_meta.get(selected[0])
        if not meta:
            return
        cat_key, orig = meta
        t, _, _, _ = parse_glossary_full(self.glossary_data.get(cat_key, {}).get(orig, ""))
        text = orig if mode == 0 else t
        self.clipboard_clear()
        self.clipboard_append(text)

    def _schedule_search(self, *_args: Any) -> None:
        if self._search_after_id:
            try:
                self.after_cancel(self._search_after_id)
            except tk.TclError:
                pass
        self._search_after_id = self.after(120, self.refresh_tree)

    def _sort_by(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = False
        self.refresh_tree()

    def _clear_form(self) -> None:
        self.tree.selection_remove(self.tree.selection())
        self.ent_orig.delete(0, tk.END)
        self.ent_trans.delete(0, tk.END)
        self.ent_aliases.delete(0, tk.END)
        self.ent_note.delete(0, tk.END)
        self.cb_gender.set("-")
        self.ent_orig.focus_set()

    def _smart_enter_save(self) -> None:
        if self.tree.selection():
            self.update_selected_term()
        else:
            self.add_new_term()

    def load_from_file(self) -> None:
        self.glossary_data = load_glossary(self.project_path)
        self.refresh_tree()

    def _save_to_disk(self) -> None:
        try:
            save_glossary(self.project_path, self.glossary_data)
        except Exception as exc:
            messagebox.showerror("Ошибка сохранения", str(exc), parent=self)

    def refresh_tree(self, keep_focus_key: tuple[str, str] | None = None) -> None:
        yview = self.tree.yview()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._row_meta.clear()

        search_term = self.var_search.get().strip().lower()
        cat_filter = self.var_cat_filter.get()

        dup_keys: set[str] = set()
        if cat_filter == FILTER_DUPLICATES:
            seen_keys: set[str] = set()
            for terms in self.glossary_data.values():
                for orig in terms:
                    if orig in seen_keys:
                        dup_keys.add(orig)
                    seen_keys.add(orig)

        rows: list[tuple[str, str, str, str, str, str, str, bool]] = []
        total_count = 0

        for cat_key, terms in self.glossary_data.items():
            display_cat = CATEGORY_MAP.get(cat_key, cat_key)
            for orig, val in terms.items():
                total_count += 1
                trans, g_code, note, aliases = parse_glossary_full(val)
                g_disp = REV_GENDER_UI_MAP.get(g_code, "") if g_code else ""
                aliases_str = ", ".join(aliases)

                if cat_filter == FILTER_MISSING_GENDER:
                    if not (cat_key == "characters" and not g_code):
                        continue
                elif cat_filter == FILTER_DUPLICATES:
                    if orig not in dup_keys:
                        continue
                elif cat_filter == FILTER_WITH_NOTES:
                    if not note:
                        continue
                elif cat_filter == FILTER_WITH_ALIASES:
                    if not aliases:
                        continue
                elif cat_filter != FILTER_ALL:
                    if display_cat != cat_filter:
                        continue

                if search_term:
                    if (
                        search_term not in orig.lower()
                        and search_term not in trans.lower()
                        and search_term not in aliases_str.lower()
                        and search_term not in note.lower()
                        and search_term not in display_cat.lower()
                    ):
                        continue

                is_warn = (cat_key == "characters" and not g_code) or not trans
                rows.append((display_cat, orig, trans, g_disp, aliases_str, note, cat_key, is_warn))

        col_idx = {
            "category": 0,
            "original": 1,
            "translation": 2,
            "gender": 3,
            "aliases": 4,
            "note": 5,
        }.get(self._sort_col, 0)
        rows.sort(key=lambda r: (r[col_idx].lower(), r[1].lower()), reverse=self._sort_desc)

        base_titles = {
            "category": "Категория",
            "original": "Оригинал (Ключ)",
            "translation": "Перевод",
            "gender": "Пол",
            "aliases": "Алиасы",
            "note": "Примечание",
        }
        for col, title in base_titles.items():
            arrow = (" ▼" if self._sort_desc else " ▲") if col == self._sort_col else ""
            self.tree.heading(col, text=f"{title}{arrow}")

        target_iid = None
        for idx, (d_cat, orig, trans, g_disp, aliases_str, note, cat_key, is_warn) in enumerate(rows):
            tag = "warn" if is_warn else ("even" if idx % 2 == 0 else "odd")
            iid = self.tree.insert(
                "", "end", values=(d_cat, orig, trans, g_disp, aliases_str, note), tags=(tag,)
            )
            self._row_meta[iid] = (cat_key, orig)
            if keep_focus_key and keep_focus_key == (cat_key, orig):
                target_iid = iid

        chars_no_gender = sum(
            1
            for val in self.glossary_data.get("characters", {}).values()
            if not parse_glossary_full(val)[1]
        )
        stats_parts = [f"Всего: {total_count}", f"Показано: {len(rows)}"]
        if chars_no_gender:
            stats_parts.append(f"Персонажей без пола: {chars_no_gender}")
        self.lbl_stats.config(text="  |  ".join(stats_parts))

        if target_iid:
            self.tree.selection_set(target_iid)
            self.tree.focus(target_iid)
            self.tree.see(target_iid)
        elif yview:
            self.tree.yview_moveto(yview[0])

    def on_tree_select(self, _event: tk.Event | None = None) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        meta = self._row_meta.get(selected[0])
        if not meta:
            return
        cat_key, orig = meta
        val = self.glossary_data.get(cat_key, {}).get(orig, "")
        trans, g_code, note, aliases = parse_glossary_full(val)

        disp_cat = CATEGORY_MAP.get(cat_key, cat_key)
        if disp_cat in CATEGORY_MAP.values():
            self.cb_category.set(disp_cat)

        self.ent_orig.delete(0, tk.END)
        self.ent_orig.insert(0, orig)

        self.ent_trans.delete(0, tk.END)
        self.ent_trans.insert(0, trans)

        self.cb_gender.set(REV_GENDER_UI_MAP.get(g_code, "-"))

        self.ent_aliases.delete(0, tk.END)
        self.ent_aliases.insert(0, ", ".join(aliases))

        self.ent_note.delete(0, tk.END)
        self.ent_note.insert(0, note)

    def _form_value(self) -> Any:
        trans = self.ent_trans.get().strip()
        g_code = GENDER_UI_MAP.get(self.cb_gender.get(), "")
        note = self.ent_note.get().strip()
        aliases = self.ent_aliases.get().strip()
        return build_glossary_value(trans, g_code, note, aliases)

    def update_selected_term(self) -> None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("Инфо", "Выберите строку для изменения или нажмите «Добавить новый».", parent=self)
            return
        meta = self._row_meta.get(selected[0])
        if not meta:
            return
        old_cat, old_orig = meta

        new_cat = REV_CATEGORY_MAP.get(self.cb_category.get(), self.cb_category.get())
        new_orig = self.ent_orig.get().strip()
        new_trans = self.ent_trans.get().strip()
        if not new_orig or not new_trans:
            messagebox.showwarning("Внимание", "Поля «Оригинал» и «Перевод» не могут быть пустыми.", parent=self)
            return

        if old_cat in self.glossary_data and old_orig in self.glossary_data[old_cat]:
            del self.glossary_data[old_cat][old_orig]

        self.glossary_data.setdefault(new_cat, {})[new_orig] = self._form_value()
        self._save_to_disk()
        self.refresh_tree(keep_focus_key=(new_cat, new_orig))

    def add_new_term(self) -> None:
        cat_key = REV_CATEGORY_MAP.get(self.cb_category.get(), self.cb_category.get())
        orig = self.ent_orig.get().strip()
        trans = self.ent_trans.get().strip()
        if not orig or not trans:
            messagebox.showwarning("Внимание", "Заполните «Оригинал» и «Перевод».", parent=self)
            return

        if orig in self.glossary_data.get(cat_key, {}):
            if not messagebox.askyesno(
                "Перезаписать?",
                f"Ключ «{orig}» уже есть в этой категории. Перезаписать перевод?",
                parent=self,
            ):
                return

        self.glossary_data.setdefault(cat_key, {})[orig] = self._form_value()
        self._save_to_disk()
        self.refresh_tree(keep_focus_key=(cat_key, orig))
        self.ent_orig.delete(0, tk.END)
        self.ent_trans.delete(0, tk.END)
        self.ent_aliases.delete(0, tk.END)
        self.ent_note.delete(0, tk.END)
        self.ent_orig.focus_set()

    def delete_term(self) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        if len(selected) > 1:
            if not messagebox.askyesno(
                "Удаление", f"Удалить выбранные термины ({len(selected)} шт.)?", parent=self
            ):
                return

        first_idx = self.tree.index(selected[0])
        for iid in selected:
            meta = self._row_meta.get(iid)
            if not meta:
                continue
            cat_key, orig = meta
            if cat_key in self.glossary_data and orig in self.glossary_data[cat_key]:
                del self.glossary_data[cat_key][orig]

        self._save_to_disk()
        self.refresh_tree()
        children = self.tree.get_children()
        if children:
            next_item = children[min(first_idx, len(children) - 1)]
            self.tree.selection_set(next_item)
            self.tree.focus(next_item)
            self.on_tree_select()
        self.tree.focus_set()

    def export_csv(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Экспорт глоссария в CSV",
            defaultextension=".csv",
            filetypes=[("CSV (UTF-8)", "*.csv")],
            initialfile=f"{os.path.basename(self.project_path)}_glossary.csv",
        )
        if not path:
            return
        try:
            cnt = export_glossary_csv(self.glossary_data, path)
            messagebox.showinfo("Экспорт завершён", f"Экспортировано терминов: {cnt}", parent=self)
        except Exception as exc:
            messagebox.showerror("Ошибка экспорта", str(exc), parent=self)

    def import_csv(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Импорт глоссария из CSV",
            filetypes=[("CSV файлы", "*.csv"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            imported = import_glossary_csv(path)
            added = 0
            backup_glossary(self.project_path, chapter_label="pre_csv_import")
            for cat, terms in imported.items():
                target = self.glossary_data.setdefault(cat, {})
                for orig, val in terms.items():
                    target[orig] = val
                    added += 1
            self._save_to_disk()
            self.refresh_tree()
            messagebox.showinfo("Импорт завершён", f"Импортировано/обновлено терминов: {added}", parent=self)
        except Exception as exc:
            messagebox.showerror("Ошибка импорта", str(exc), parent=self)

    def show_diagnostics(self) -> None:
        diag = diagnose_glossary(self.glossary_data)
        lines = [
            f"Всего терминов: {diag.total_terms}  (с примечаниями: {diag.with_notes_count}, с алиасами: {diag.with_aliases_count})",
            "",
        ]
        for cat, cnt in diag.per_category.items():
            lines.append(f"  • {CATEGORY_MAP.get(cat, cat)}: {cnt}")
        lines.append("")
        lines.append(f"Дубликатов ключей между категориями: {len(diag.duplicate_keys)}")
        if diag.duplicate_keys:
            for k, cats in diag.duplicate_keys[:10]:
                lines.append(f"    - {k} ({', '.join(cats)})")
        lines.append(f"Персонажей без указанного пола: {len(diag.characters_missing_gender)}")
        lines.append(f"Записей с пустым переводом: {len(diag.empty_translations)}")
        messagebox.showinfo("Диагностика глоссария", "\n".join(lines), parent=self)

    def open_backup_restore(self) -> None:
        backups = list_glossary_backups(self.project_path)
        if not backups:
            messagebox.showinfo("Бэкапы", "Для этого проекта пока нет сохранённых бэкапов.", parent=self)
            return

        dlg = tk.Toplevel(self)
        dlg.title("Восстановление глоссария из бэкапа")
        center_toplevel(dlg, self, 540, 380)
        dlg.configure(bg=self.colors["bg"])
        dlg.transient(self)
        dlg.grab_set()

        frame = ttk.Frame(dlg, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Выберите резервную копию (сначала самые свежие):").pack(anchor="w", pady=(0, 6))

        lb_frame = ttk.Frame(frame)
        lb_frame.pack(fill="both", expand=True, pady=(0, 10))
        lb = tk.Listbox(
            lb_frame,
            bg=self.colors["text_bg"],
            fg=self.colors["text_fg"],
            selectbackground=self.colors["accent"],
            selectforeground="#ffffff",
            font=("Consolas", 10),
        )
        sb = ttk.Scrollbar(lb_frame, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        lb.pack(side="left", fill="both", expand=True)

        for bpath in backups:
            mtime = datetime.fromtimestamp(os.path.getmtime(bpath)).strftime("%Y-%m-%d %H:%M:%S")
            size_kb = os.path.getsize(bpath) / 1024.0
            lb.insert(tk.END, f"{os.path.basename(bpath)}   ({mtime}, {size_kb:.1f} KB)")

        def do_restore() -> None:
            sel = lb.curselection()
            if not sel:
                return
            chosen = backups[sel[0]]
            if not messagebox.askyesno(
                "Подтверждение",
                f"Восстановить глоссарий из {os.path.basename(chosen)}?\n"
                "(Текущая версия автоматически сохранится в бэкап перед откатом.)",
                parent=dlg,
            ):
                return
            backup_glossary(self.project_path, chapter_label="pre_restore")
            shutil.copy2(chosen, os.path.join(self.project_path, "glossary.json"))
            self.load_from_file()
            dlg.destroy()
            messagebox.showinfo("Готово", "Глоссарий успешно восстановлен!", parent=self)

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="Отмена", command=dlg.destroy).pack(side="right")
        ttk.Button(btns, text="⏪ Восстановить", command=do_restore, style="Success.TButton").pack(
            side="right", padx=(0, 8)
        )
