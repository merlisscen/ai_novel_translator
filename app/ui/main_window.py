"""Main application window for AI Novel Translator v15.0."""

from __future__ import annotations

import os
import shutil
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk

try:
    import pyperclip

    HAS_PYPERCLIP = True
except ImportError:
    HAS_PYPERCLIP = False

from .. import APP_NAME, APP_VERSION
from ..chapter_service import (
    QueueItem,
    build_translation_prompt,
    clear_draft,
    delete_chapter_files,
    get_latest_and_next_chapter,
    get_translations_dir,
    list_chapter_numbers,
    load_draft,
    save_draft,
    save_translated_chapter,
    split_raw_chapter,
)
from ..config import GLOBAL_PROMPT_FILE, PROJECTS_ROOT, settings
from ..docx_exporter import HAS_DOCX
from ..filter_engine import (
    MATCH_FUZZY,
    MATCH_PARTIAL,
    NativeFilterBridge,
    filter_glossary,
    find_highlight_spans,
)
from ..glossary_manager import (
    apply_glossary_changes,
    auto_fix_translation,
    backup_glossary,
    compute_glossary_diff,
    empty_glossary,
    load_glossary,
    parse_ai_response,
    save_glossary,
    validate_translation_qa,
)
from ..llm_client import LLMClientError, LLMConfig, stream_chat_completion
from ..prompt_templates import (
    ensure_global_prompt_file,
    load_project_meta,
    render_instruction_template,
    save_project_meta,
)
from ..updater import UpdateCandidate, scan_downloads_for_update
from .dialogs import (
    APISettingsDialog,
    BatchQueueDialog,
    ChaptersManagerDialog,
    FilterPreviewDialog,
    GlobalSearchDialog,
    GlossaryDiffDialog,
    ProjectEditorDialog,
    QAWarningDialog,
    QuickAddTermDialog,
    UpdateDialog,
)
from .glossary_editor import GlossaryEditor
from .text_editor import TextFileEditor
from .utils import (
    apply_ttk_theme,
    attach_tooltip,
    center_toplevel,
    current_colors,
    current_theme_name,
    open_path_in_os,
    setup_rus_hotkeys,
    style_text_widget,
)

CONTEXT_MODES = {
    "Без контекста": "none",
    "Хвост пред. главы (3000 симв.)": "tail_3000",
    "Предыдущая глава целиком": "full",
}
REV_CONTEXT_MODES = {v: k for k, v in CONTEXT_MODES.items()}


class TranslatorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{APP_NAME} v{APP_VERSION}")

        saved_geometry = settings.get("main_geometry")
        if saved_geometry:
            self.root.geometry(saved_geometry)
        else:
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            x = max(20, (sw - 1200) // 2)
            y = max(20, (sh - 880) // 2)
            self.root.geometry(f"1200x880+{x}+{y}")

        self.dir_project: str | None = None
        self.monitoring: bool = False
        self._monitor_after_id: str | None = None
        self._last_clipboard: str | None = None
        self._last_copied_prompt: str | None = None
        self._last_prompt_glossary: dict | None = None
        self._api_busy: bool = False
        self._api_cancel_event: threading.Event | None = None
        self._batch_running: bool = False
        self._pending_second_half: str | None = None
        self._pending_update: UpdateCandidate | None = None
        self._child_windows: list[tk.Toplevel] = []
        self._draft_after_id: str | None = None
        self._loading_draft: bool = False

        # Batch queue state
        self.queue: list[QueueItem] = []
        self._active_queue_item: QueueItem | None = None
        self.var_conveyor = tk.BooleanVar(value=False)

        # UI state variables (persisted in settings.json)
        self.var_smart_filter = tk.BooleanVar(value=bool(settings.get("smart_filter", True)))
        self.var_fuzzy = tk.BooleanVar(value=bool(settings.get("filter_fuzzy", True)))
        self.var_partial = tk.BooleanVar(value=bool(settings.get("filter_partial", True)))
        self.var_confirm_glos = tk.BooleanVar(value=bool(settings.get("confirm_glossary_changes", True)))
        self.var_qa_check = tk.BooleanVar(value=bool(settings.get("qa_check_before_save", True)))
        self.var_auto_clear = tk.BooleanVar(value=bool(settings.get("auto_clear_after_save", False)))
        self.var_context_mode = tk.StringVar(
            value=REV_CONTEXT_MODES.get(
                settings.get("context_mode", "tail_3000"), "Хвост пред. главы (3000 симв.)"
            )
        )

        self.root.protocol("WM_DELETE_WINDOW", self.on_app_close)

        self._setup_ui()
        self._setup_hotkeys()
        self.apply_theme()

        os.makedirs(PROJECTS_ROOT, exist_ok=True)
        self.scan_projects()

        backend = NativeFilterBridge.backend_label()
        docx_note = "DOCX: OK" if HAS_DOCX else "DOCX: нет python-docx (.txt fallback)"
        self.set_status(
            f"Готов к работе  |  Фильтр: {backend}  |  {docx_note}  |  Ctrl+Enter: промпт, Ctrl+S: сохранить, Ctrl+G: глоссарий, Ctrl+Shift+F: поиск"
        )

        # Non-blocking background check for update ZIP in Downloads
        if settings.get("auto_check_updates", True):
            self.root.after(1200, self._check_updates_async)

    # --- CLIPBOARD HELPERS (pyperclip with Tk fallback) ---

    def _clipboard_set(self, text: str) -> None:
        if HAS_PYPERCLIP:
            pyperclip.copy(text)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def _clipboard_get(self) -> str:
        if HAS_PYPERCLIP:
            return pyperclip.paste() or ""
        try:
            return str(self.root.clipboard_get())
        except tk.TclError:
            return ""

    # --- LIFECYCLE & THEME ---

    def on_app_close(self) -> None:
        self._stop_monitoring()
        if self._api_cancel_event:
            self._api_cancel_event.set()
        self._flush_draft_now()
        settings.update(
            {
                "main_geometry": self.root.geometry(),
                "smart_filter": bool(self.var_smart_filter.get()),
                "filter_fuzzy": bool(self.var_fuzzy.get()),
                "filter_partial": bool(self.var_partial.get()),
                "confirm_glossary_changes": bool(self.var_confirm_glos.get()),
                "qa_check_before_save": bool(self.var_qa_check.get()),
                "auto_clear_after_save": bool(self.var_auto_clear.get()),
                "context_mode": CONTEXT_MODES.get(self.var_context_mode.get(), "tail_3000"),
            }
        )
        if self.combo_projects.get():
            settings.set("last_project", self.combo_projects.get())
        self.root.destroy()

    def toggle_theme(self) -> None:
        new_theme = "dark" if current_theme_name() == "light" else "light"
        settings.set("theme", new_theme)
        self.apply_theme()

    def apply_theme(self) -> None:
        c = apply_ttk_theme(self.root, current_theme_name())
        style_text_widget(self.txt_raw, c)
        style_text_widget(self.txt_response, c)
        self.txt_raw.tag_configure("hl_exact", background=c["hl_exact"])
        self.txt_raw.tag_configure("hl_fuzzy", background=c["hl_fuzzy"])
        self.txt_raw.tag_configure("hl_partial", background=c["hl_partial"])
        self.btn_theme.config(text="☀" if current_theme_name() == "dark" else "☾")

        alive: list[tk.Toplevel] = []
        for win in self._child_windows:
            try:
                if win.winfo_exists():
                    alive.append(win)
                    if hasattr(win, "refresh_theme"):
                        win.refresh_theme()  # type: ignore[attr-defined]
            except tk.TclError:
                pass
        self._child_windows = alive

    def _register_child(self, win: tk.Toplevel) -> None:
        self._child_windows.append(win)

    def set_status(self, message: str) -> None:
        self.lbl_status.config(text=message)

    def _setup_hotkeys(self) -> None:
        self.root.bind("<Control-Return>", lambda e: self.generate_prompt())
        self.root.bind("<Control-s>", lambda e: self.process_response())
        self.root.bind("<Control-S>", lambda e: self.process_response())
        self.root.bind("<Control-g>", lambda e: self.open_glossary_editor())
        self.root.bind("<Control-G>", lambda e: self.open_glossary_editor())
        self.root.bind("<Control-Shift-F>", lambda e: self.open_global_search())
        self.root.bind("<Control-Shift-f>", lambda e: self.open_global_search())

    # --- AUTO-UPDATE CHECK ---

    def _check_updates_async(self) -> None:
        def worker() -> None:
            cand = scan_downloads_for_update()
            if cand is not None:
                self.root.after(0, self._on_update_found, cand)

        threading.Thread(target=worker, daemon=True).start()

    def _on_update_found(self, cand: UpdateCandidate) -> None:
        self._pending_update = cand
        self.btn_update.config(
            text=f"⬆ Обновить (v{cand.version})!",
            style="Success.TButton",
        )
        self.set_status(
            f"✨ В папке «Загрузки» найден архив обновления v{cand.version} ({os.path.basename(cand.zip_path)}) — нажмите «⬆ Обновить»!"
        )

    def open_update_dialog(self) -> None:
        UpdateDialog(self.root, candidate=self._pending_update, on_restart=self.on_app_close)

    # --- UI CONSTRUCTION ---

    def _setup_ui(self) -> None:
        main = ttk.Frame(self.root, padding=(14, 12, 14, 6))
        main.pack(fill="both", expand=True)

        # Top project bar
        frame_top = ttk.Frame(main)
        frame_top.pack(fill="x", pady=(0, 8))

        ttk.Label(frame_top, text="📂 Проект:", font=("Segoe UI", 11, "bold")).pack(side="left", padx=(0, 6))
        self.combo_projects = ttk.Combobox(frame_top, state="readonly", width=24, font=("Segoe UI", 10))
        self.combo_projects.pack(side="left", padx=(0, 4))
        self.combo_projects.bind("<<ComboboxSelected>>", self.on_project_change)

        btn_edit_proj = ttk.Button(frame_top, text="⚙", width=3, command=self.edit_current_project)
        btn_edit_proj.pack(side="left", padx=2)
        attach_tooltip(
            btn_edit_proj,
            "Настройки проекта\nИзменить название, язык оригинала, жанры, локальный промпт или память сюжета.",
        )

        btn_del_proj = ttk.Button(
            frame_top, text="🗑", width=3, command=self.delete_current_project, style="Danger.TButton"
        )
        btn_del_proj.pack(side="left", padx=2)
        attach_tooltip(
            btn_del_proj,
            "Удалить проект\nПолностью удалить текущий проект, его главы и глоссарий с диска (с подтверждением).",
        )

        ttk.Button(frame_top, text="✚ Новый", command=self.create_new_project).pack(side="left", padx=(3, 8))

        self.lbl_project_badge = ttk.Label(frame_top, text="", style="Muted.TLabel", font=("Segoe UI", 9))
        self.lbl_project_badge.pack(side="left", padx=(4, 8))

        ttk.Frame(frame_top).pack(side="left", fill="x", expand=True)

        self.btn_theme = ttk.Button(frame_top, text="☾", width=3, command=self.toggle_theme)
        self.btn_theme.pack(side="right", padx=(4, 0))
        self.btn_update = ttk.Button(frame_top, text="⬆ Обновить", command=self.open_update_dialog)
        self.btn_update.pack(side="right", padx=3)
        ttk.Button(frame_top, text="📂 Папка", command=self.open_current_folder).pack(side="right", padx=3)
        ttk.Button(frame_top, text="🔑 API", command=self.open_api_settings).pack(side="right", padx=3)
        ttk.Button(frame_top, text="📝 Шаблон", command=self.open_global_prompt_editor).pack(side="right", padx=3)
        ttk.Button(frame_top, text="📚 Главы", command=self.open_chapters_manager).pack(side="right", padx=3)
        ttk.Button(frame_top, text="📖 Глоссарий", command=self.open_glossary_editor).pack(side="right", padx=3)

        # Resizable vertical split
        paned = ttk.PanedWindow(main, orient=tk.VERTICAL)
        paned.pack(fill="both", expand=True)

        # --- STEP 1: RAW TEXT ---
        frame_step1 = ttk.LabelFrame(paned, text=" ШАГ 1: Исходный текст главы (RAW) ", padding=10)
        paned.add(frame_step1, weight=1)

        f_raw_top = ttk.Frame(frame_step1)
        f_raw_top.pack(fill="x", pady=(0, 5))
        self.lbl_raw_stats = ttk.Label(
            f_raw_top, text="Символов: 0 | Слов: 0  (ПКМ по слову -> добавить в глоссарий)", style="Muted.TLabel"
        )
        self.lbl_raw_stats.pack(side="left")

        ttk.Button(f_raw_top, text="Очистить", command=self._clear_raw).pack(side="right")
        ttk.Button(f_raw_top, text="📋 Вставить", command=self._paste_raw).pack(side="right", padx=(0, 5))
        self.btn_second_half = ttk.Button(
            f_raw_top, text="➡ 2-я часть", command=self._load_second_half, style="Accent.TButton"
        )
        ttk.Button(f_raw_top, text="✂ Разбить на 2", command=self._split_raw_chapter).pack(
            side="right", padx=(0, 5)
        )
        ttk.Button(f_raw_top, text="🎨 Подсветить термины", command=self.highlight_terms_in_raw).pack(
            side="right", padx=(0, 5)
        )
        self.btn_queue = ttk.Button(f_raw_top, text="📥 Очередь", command=self.open_batch_queue)
        self.btn_queue.pack(side="right", padx=(0, 5))

        self.txt_raw = scrolledtext.ScrolledText(
            frame_step1, height=8, font=("Consolas", 11), relief="solid", bd=1, undo=True, wrap=tk.WORD
        )
        self.txt_raw.pack(fill="both", expand=True, pady=(0, 8))
        setup_rus_hotkeys(self.txt_raw)
        self.txt_raw.bind("<KeyRelease>", lambda e: (self._update_raw_stats(), self._schedule_draft_save()))
        self.txt_raw.bind("<<Paste>>", lambda e: self.root.after(20, lambda: (self._update_raw_stats(), self._schedule_draft_save())))
        self._setup_raw_context_menu()

        f_opts = ttk.Frame(frame_step1)
        f_opts.pack(fill="x")

        self.chk_smart_filter = ttk.Checkbutton(
            f_opts,
            text="✨ Умный фильтр",
            variable=self.var_smart_filter,
            command=self._sync_filter_checkboxes,
        )
        self.chk_smart_filter.pack(side="left")
        attach_tooltip(
            self.chk_smart_filter,
            "Умный фильтр глоссария\nДобавляет в промпт только те термины, которые реально встречаются в этой главе (экономит токены и уменьшает ошибки ИИ). Если выключить — отправится весь глоссарий целиком.",
        )
        self.chk_fuzzy = ttk.Checkbutton(f_opts, text="Fuzzy", variable=self.var_fuzzy)
        self.chk_fuzzy.pack(side="left", padx=(6, 0))
        attach_tooltip(
            self.chk_fuzzy,
            "Нечёткий поиск (Fuzzy)\nНаходит термины из глоссария даже при опечатках автора в оригинале (1–3 буквы разницы или перестановки символов).",
        )
        self.chk_partial = ttk.Checkbutton(f_opts, text="Части", variable=self.var_partial)
        self.chk_partial.pack(side="left", padx=(4, 10))
        attach_tooltip(
            self.chk_partial,
            "Поиск по частям\nПодхватывает составные имена и названия, если в главе встретилась только часть термина (например, только имя без фамилии или титула).",
        )

        ttk.Label(f_opts, text="Контекст:").pack(side="left")
        self.cb_context = ttk.Combobox(
            f_opts,
            textvariable=self.var_context_mode,
            values=list(CONTEXT_MODES.keys()),
            state="readonly",
            width=25,
        )
        self.cb_context.pack(side="left", padx=(4, 8))

        self.btn_api_translate = ttk.Button(
            f_opts, text="🤖 Через API", command=self.translate_via_api
        )
        self.btn_api_translate.pack(side="right", padx=(5, 0))
        ttk.Button(
            f_opts,
            text="📄 Сгенерировать Промпт",
            command=self.generate_prompt,
            style="Accent.TButton",
        ).pack(side="right", padx=(5, 0))
        ttk.Button(f_opts, text="🔍 Проверить фильтр", command=self.preview_filter).pack(side="right")

        self._sync_filter_checkboxes()

        # --- STEP 2: AI RESPONSE & SAVE ---
        frame_step2 = ttk.LabelFrame(paned, text=" ШАГ 2: Ответ ИИ и Сохранение ", padding=10)
        paned.add(frame_step2, weight=1)

        f_chap = ttk.Frame(frame_step2)
        f_chap.pack(fill="x", pady=(0, 8))

        ttk.Label(f_chap, text="Глава №:", font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 4))
        ttk.Button(f_chap, text="−", width=2, command=lambda: self.change_chapter_num(-1)).pack(
            side="left", padx=1
        )
        self.ent_chapter = ttk.Entry(f_chap, width=6, font=("Segoe UI", 10), justify="center")
        self.ent_chapter.pack(side="left", padx=2)
        setup_rus_hotkeys(self.ent_chapter)
        ttk.Button(f_chap, text="+", width=2, command=lambda: self.change_chapter_num(1)).pack(
            side="left", padx=1
        )
        ttk.Button(f_chap, text="Авто", command=self.update_next_chapter, width=5).pack(
            side="left", padx=(6, 4)
        )
        ttk.Button(f_chap, text="🗑 Удал. посл.", command=self.delete_latest_chapter).pack(
            side="left", padx=(2, 6)
        )
        self.lbl_last_chapter = ttk.Label(f_chap, text="Сущ: —", style="Muted.TLabel")
        self.lbl_last_chapter.pack(side="left", padx=(0, 10))

        self.chk_confirm_glos = ttk.Checkbutton(
            f_chap, text="Ревью глоссария", variable=self.var_confirm_glos
        )
        self.chk_confirm_glos.pack(side="left", padx=(0, 6))
        attach_tooltip(
            self.chk_confirm_glos,
            "Ревью глоссария\nПосле перевода главы покажет окно сравнения новых и изменённых терминов от ИИ. Вы сможете вручную отметить галочками, что добавить в глоссарий, а что пропустить.",
        )

        self.chk_qa_check = ttk.Checkbutton(f_chap, text="QA-проверка", variable=self.var_qa_check)
        self.chk_qa_check.pack(side="left", padx=(0, 6))
        attach_tooltip(
            self.chk_qa_check,
            "QA-проверка качества\nПеред сохранением главы проверит перевод на типичные ошибки ИИ: непереведённые иероглифы/хангыль, утечку пометок [М]/[Ж] и (Пол: ...), незакрытую разметку ** и пропущенные термины глоссария.",
        )

        self.chk_auto_clear = ttk.Checkbutton(f_chap, text="Очищать поля", variable=self.var_auto_clear)
        self.chk_auto_clear.pack(side="left")
        attach_tooltip(
            self.chk_auto_clear,
            "Очищать поля после сохранения\nЕсли включено, после успешного сохранения главы поля «Исходный текст (RAW)» и «Ответ ИИ» очистятся автоматически, чтобы сразу вставить следующую главу.",
        )

        self.btn_monitor = ttk.Button(
            f_chap,
            text="📡 Жду ответа из буфера...",
            command=self.toggle_monitoring,
            style="Monitor.TButton",
        )
        self.btn_monitor.pack(side="right")
        ttk.Button(f_chap, text="✨ Авто-фикс", command=self.run_manual_autofix).pack(
            side="right", padx=(0, 6)
        )

        self.txt_response = scrolledtext.ScrolledText(
            frame_step2, height=11, font=("Consolas", 11), relief="solid", bd=1, undo=True, wrap=tk.WORD
        )
        self.txt_response.pack(fill="both", expand=True, pady=(0, 8))
        setup_rus_hotkeys(self.txt_response)
        self.txt_response.bind("<KeyRelease>", lambda e: self._schedule_draft_save())
        self.txt_response.bind("<<Paste>>", lambda e: self.root.after(20, self._schedule_draft_save))

        ttk.Button(
            frame_step2,
            text="💾 Сохранить главу (DOCX + Обновить Глоссарий)  [Ctrl+S]",
            command=self.process_response,
            style="Success.TButton",
        ).pack(fill="x", ipady=4)

        # Bottom status bar
        status_bar = ttk.Frame(self.root, style="Status.TFrame")
        status_bar.pack(fill="x", side="bottom")
        self.lbl_status = ttk.Label(status_bar, text="", style="Status.TLabel", anchor="w")
        self.lbl_status.pack(fill="x", side="left", expand=True)

    # --- RAW CONTEXT MENU, HIGHLIGHT & SPLITTER ---

    def _setup_raw_context_menu(self) -> None:
        self.raw_menu = tk.Menu(self.root, tearoff=0)
        self.raw_menu.add_command(
            label="➕ Добавить выделенное в глоссарий...", command=self._quick_add_selection
        )
        self.raw_menu.add_separator()
        self.raw_menu.add_command(
            label="Копировать", command=lambda: self.txt_raw.event_generate("<<Copy>>")
        )
        self.raw_menu.add_command(
            label="Вставить", command=lambda: self.txt_raw.event_generate("<<Paste>>")
        )
        self.raw_menu.add_command(
            label="Выделить всё", command=lambda: self.txt_raw.tag_add("sel", "1.0", "end-1c")
        )
        self.txt_raw.bind("<Button-3>", self._show_raw_context_menu)

    def _show_raw_context_menu(self, event: tk.Event) -> None:
        try:
            self.raw_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.raw_menu.grab_release()

    def _quick_add_selection(self) -> None:
        if not self.dir_project:
            messagebox.showwarning("Внимание", "Сначала выберите проект.")
            return
        selected = ""
        try:
            selected = self.txt_raw.get("sel.first", "sel.last").strip()
        except tk.TclError:
            pass
        dlg = QuickAddTermDialog(self.root, self.dir_project, initial_orig=selected)
        self.root.wait_window(dlg)
        if dlg.added:
            self._update_project_badge()
            self.set_status(f"Термин «{selected or 'новый'}» добавлен в глоссарий.")

    def highlight_terms_in_raw(self) -> None:
        if not self.dir_project:
            return
        raw = self.txt_raw.get("1.0", "end-1c")
        for tag in ("hl_exact", "hl_fuzzy", "hl_partial"):
            self.txt_raw.tag_remove(tag, "1.0", tk.END)
        if not raw.strip():
            return

        full_glos = load_glossary(self.dir_project)
        res = filter_glossary(
            raw,
            full_glos,
            smart_filter=True,
            enable_condensed=True,
            enable_fuzzy=bool(self.var_fuzzy.get()),
            enable_partial=bool(self.var_partial.get()),
        )
        spans = find_highlight_spans(raw, res.matches)
        for start, end, code in spans:
            if code == MATCH_FUZZY:
                tag = "hl_fuzzy"
            elif code == MATCH_PARTIAL:
                tag = "hl_partial"
            else:
                tag = "hl_exact"
            self.txt_raw.tag_add(tag, f"1.0+{start}c", f"1.0+{end}c")

        self.set_status(
            f"Подсвечено вхождений: {len(spans)} ({res.matched_count} уник. терминов за {res.elapsed_ms:.2f} мс, {res.backend})"
        )

    def _split_raw_chapter(self) -> None:
        raw = self.txt_raw.get("1.0", "end-1c").strip()
        if len(raw) < 200:
            messagebox.showinfo("Инфо", "Текст слишком короткий для разделения.")
            return
        part1, part2 = split_raw_chapter(raw)
        if not part2:
            return
        self._pending_second_half = part2
        self.txt_raw.delete("1.0", tk.END)
        self.txt_raw.insert("1.0", part1)
        self._update_raw_stats()
        self.btn_second_half.pack(side="right", padx=(0, 5))
        self.set_status(
            f"Глава разбита: 1-я часть ({len(part1):,} симв.) в окне, 2-я часть ({len(part2):,} симв.) ждёт по кнопке «➡ 2-я часть»."
        )

    def _load_second_half(self) -> None:
        if not self._pending_second_half:
            return
        self.txt_raw.delete("1.0", tk.END)
        self.txt_raw.insert("1.0", self._pending_second_half)
        self._pending_second_half = None
        self.btn_second_half.pack_forget()
        self._update_raw_stats()
        self.set_status("Загружена 2-я часть главы.")

    def _sync_filter_checkboxes(self) -> None:
        state = "normal" if self.var_smart_filter.get() else "disabled"
        self.chk_fuzzy.config(state=state)
        self.chk_partial.config(state=state)

    def _update_raw_stats(self) -> None:
        raw = self.txt_raw.get("1.0", "end-1c")
        words = len(raw.split()) if raw.strip() else 0
        self.lbl_raw_stats.config(text=f"Символов: {len(raw):,} | Слов: {words:,}")

    def _clear_raw(self) -> None:
        self.txt_raw.delete("1.0", tk.END)
        self._update_raw_stats()

    def _paste_raw(self) -> None:
        txt = self._clipboard_get()
        if not txt:
            return
        self.txt_raw.delete("1.0", tk.END)
        self.txt_raw.insert("1.0", txt)
        self._update_raw_stats()

    # --- PROJECTS ---

    def _update_project_badge(self) -> None:
        if not self.dir_project or not os.path.isdir(self.dir_project):
            self.lbl_project_badge.config(text="")
            return
        meta = load_project_meta(self.dir_project)
        chaps = len(list_chapter_numbers(self.dir_project))
        glos = load_glossary(self.dir_project)
        terms_cnt = sum(len(v) for v in glos.values() if isinstance(v, dict))
        self.lbl_project_badge.config(
            text=f"{meta.get('lang', '?')}  |  Глав: {chaps}  |  Терминов: {terms_cnt}"
        )

    def scan_projects(self) -> None:
        projects = sorted(
            d for d in os.listdir(PROJECTS_ROOT) if os.path.isdir(os.path.join(PROJECTS_ROOT, d))
        )
        self.combo_projects["values"] = projects

        last_project = settings.get("last_project")
        if last_project and last_project in projects:
            self.combo_projects.set(last_project)
            self.on_project_change(None)
        elif projects:
            self.combo_projects.current(0)
            self.on_project_change(None)
        else:
            self.combo_projects.set("")
            self.dir_project = None
            self.lbl_last_chapter.config(text="Сущ: —")
            self.lbl_project_badge.config(text="")

    def on_project_change(self, _event: tk.Event | None) -> None:
        # Save outgoing project's draft before switching
        if self.dir_project:
            self._flush_draft_now()
        name = self.combo_projects.get()
        if not name:
            self.dir_project = None
            self.lbl_project_badge.config(text="")
            return
        self.dir_project = os.path.join(PROJECTS_ROOT, name)
        settings.set("last_project", name)
        self._last_prompt_glossary = None
        self.update_next_chapter()
        self._update_project_badge()
        self._restore_project_draft()

    # --- DRAFT AUTO-SAVE & RESTORE ---

    def _schedule_draft_save(self) -> None:
        if self._loading_draft or not self.dir_project:
            return
        if self._draft_after_id is not None:
            try:
                self.root.after_cancel(self._draft_after_id)
            except tk.TclError:
                pass
        self._draft_after_id = self.root.after(3500, self._flush_draft_now)

    def _flush_draft_now(self) -> None:
        self._draft_after_id = None
        if self._loading_draft or not self.dir_project:
            return
        try:
            raw = self.txt_raw.get("1.0", "end-1c")
            resp = self.txt_response.get("1.0", "end-1c")
            chap = self.ent_chapter.get().strip()
            save_draft(self.dir_project, raw, resp, chap)
        except Exception:
            pass

    def _restore_project_draft(self) -> None:
        if not self.dir_project:
            return
        draft = load_draft(self.dir_project)
        self._loading_draft = True
        try:
            self.txt_raw.delete("1.0", tk.END)
            self.txt_response.delete("1.0", tk.END)
            if draft:
                if draft.get("raw"):
                    self.txt_raw.insert("1.0", draft["raw"])
                if draft.get("response"):
                    self.txt_response.insert("1.0", draft["response"])
                if draft.get("chapter"):
                    self.ent_chapter.delete(0, tk.END)
                    self.ent_chapter.insert(0, str(draft["chapter"]))
                self._update_raw_stats()
                self.set_status("📝 Восстановлен несохранённый черновик этого проекта.")
            else:
                self._update_raw_stats()
        finally:
            self._loading_draft = False

    def open_global_search(self) -> None:
        if not self.dir_project:
            messagebox.showwarning("Внимание", "Сначала выберите проект.")
            return
        self._register_child(GlobalSearchDialog(self.root, self.dir_project))

    # --- BATCH CHAPTER QUEUE ---

    def _update_queue_button(self) -> None:
        pending = sum(1 for item in self.queue if item.status == "Ожидает")
        if pending > 0:
            self.btn_queue.config(text=f"📥 Очередь ({pending})", style="Accent.TButton")
        elif self.queue:
            self.btn_queue.config(text=f"📥 Очередь (0/{len(self.queue)})", style="TButton")
        else:
            self.btn_queue.config(text="📥 Очередь", style="TButton")

    def open_batch_queue(self) -> None:
        if not self.dir_project:
            messagebox.showwarning("Внимание", "Сначала выберите проект.")
            return
        BatchQueueDialog(
            self.root,
            queue=self.queue,
            var_conveyor=self.var_conveyor,
            on_load_next=self.load_next_from_queue,
            on_run_api_batch=self.start_api_batch_queue,
            on_changed=self._update_queue_button,
        )

    def _next_pending_queue_item(self) -> QueueItem | None:
        for item in self.queue:
            if item.status == "Ожидает":
                return item
        return None

    def load_next_from_queue(self, auto_prompt: bool = False) -> bool:
        item = self._next_pending_queue_item()
        if item is None:
            self._active_queue_item = None
            self._update_queue_button()
            return False
        self._active_queue_item = item
        item.status = "В работе"
        self.txt_raw.delete("1.0", tk.END)
        self.txt_raw.insert("1.0", item.raw_text)
        self.txt_response.delete("1.0", tk.END)
        self._update_raw_stats()
        self._update_queue_button()
        self.set_status(f"📥 Загружена глава из очереди: {item.label}")
        if auto_prompt:
            self.generate_prompt(silent_popup=True)
        return True

    def start_api_batch_queue(self) -> None:
        if self._api_busy:
            messagebox.showinfo("Очередь", "Дождитесь завершения текущего запроса к API.")
            return
        if not self._next_pending_queue_item():
            messagebox.showinfo("Очередь пуста", "В очереди нет необработанных глав.")
            return
        if not self._ensure_api_configured():
            return
        self._batch_running = True
        self._run_next_batch_api_item()

    def _run_next_batch_api_item(self) -> None:
        if not self._batch_running:
            return
        if not self.load_next_from_queue(auto_prompt=False):
            self._batch_running = False
            self.set_status("✅ Пакетный перевод очереди через API завершён!")
            messagebox.showinfo("Очередь завершена", "Все главы из очереди переведены и сохранены!")
            return
        self.translate_via_api(batch_mode=True)

    def create_new_project(self) -> None:
        dialog = ProjectEditorDialog(self.root, edit_mode=False)
        self.root.wait_window(dialog)
        data = dialog.result
        if not data:
            return

        path = os.path.join(PROJECTS_ROOT, data["name"])
        if os.path.exists(path):
            messagebox.showerror("Ошибка", f"Проект «{data['name']}» уже существует.")
            return

        try:
            os.makedirs(os.path.join(path, "translations"), exist_ok=True)
            os.makedirs(os.path.join(path, "glossary_backups"), exist_ok=True)
            save_glossary(path, empty_glossary())
            save_project_meta(path, {"name": data["name"], "lang": data["lang"], "genres": data["genres"]})

            instr_text = render_instruction_template(data["lang"], data["genres"], data["name"])
            with open(os.path.join(path, "system_instruction.txt"), "w", encoding="utf-8") as f:
                f.write(instr_text)

            self.scan_projects()
            self.combo_projects.set(data["name"])
            self.on_project_change(None)
            self.set_status(f"Создан новый проект: {data['name']}")
            messagebox.showinfo("Успех", f"Проект «{data['name']}» успешно создан!")
        except Exception as exc:
            messagebox.showerror("Ошибка создания проекта", str(exc))

    def edit_current_project(self) -> None:
        name = self.combo_projects.get()
        if not name or not self.dir_project:
            return

        current_data = load_project_meta(self.dir_project)
        dialog = ProjectEditorDialog(self.root, edit_mode=True, current_data=current_data)
        self.root.wait_window(dialog)
        data = dialog.result
        if not data:
            return

        try:
            new_path = os.path.join(PROJECTS_ROOT, data["name"])
            save_project_meta(new_path, {"name": data["name"], "lang": data["lang"], "genres": data["genres"]})

            if data.get("regenerate_prompt"):
                instr_text = render_instruction_template(data["lang"], data["genres"], data["name"])
                with open(os.path.join(new_path, "system_instruction.txt"), "w", encoding="utf-8") as f:
                    f.write(instr_text)

            self.scan_projects()
            self.combo_projects.set(data["name"])
            self.on_project_change(None)
            msg = "Настройки проекта обновлены." + (
                " Промпт пересоздан." if data.get("regenerate_prompt") else " Локальный промпт сохранён без изменений."
            )
            self.set_status(msg)
            messagebox.showinfo("Успех", msg)
        except Exception as exc:
            messagebox.showerror("Ошибка", str(exc))

    def delete_current_project(self) -> None:
        name = self.combo_projects.get().strip()
        if not name or not self.dir_project or not os.path.isdir(self.dir_project):
            messagebox.showinfo("Инфо", "Нет выбранного проекта для удаления.")
            return

        if self._api_busy:
            messagebox.showwarning(
                "Операция выполняется",
                "Сначала дождитесь завершения или отмените текущий запрос к API.",
            )
            return

        target_dir = os.path.abspath(self.dir_project)
        projects_root_abs = os.path.abspath(PROJECTS_ROOT)
        if not target_dir.startswith(projects_root_abs + os.sep):
            messagebox.showerror("Ошибка безопасности", f"Некорректный путь проекта:\n{target_dir}")
            return

        chaps_count = len(list_chapter_numbers(target_dir))
        glos = load_glossary(target_dir)
        terms_count = sum(len(v) for v in glos.values() if isinstance(v, dict))

        if not messagebox.askyesno(
            "Удаление проекта",
            f"Вы действительно хотите БЕЗВОЗВРАТНО удалить проект «{name}»?\n\n"
            f"Переведённых глав: {chaps_count}\n"
            f"Терминов в глоссарии: {terms_count}\n\n"
            "Будут удалены все главы, глоссарий, бэкапы и настройки этого проекта!",
            icon="warning",
            default="no",
        ):
            return

        if chaps_count > 0 or terms_count > 0:
            if not messagebox.askyesno(
                "Финальное подтверждение",
                f"В проекте «{name}» есть данные (глав: {chaps_count}, терминов: {terms_count}).\n"
                "Восстановить их после удаления будет невозможно.\n\nУдалить окончательно?",
                icon="warning",
                default="no",
            ):
                return

        self._stop_monitoring()
        if self._draft_after_id is not None:
            try:
                self.root.after_cancel(self._draft_after_id)
            except tk.TclError:
                pass
            self._draft_after_id = None

        for win in list(self._child_windows):
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass
        self._child_windows.clear()

        self.dir_project = None
        self._last_prompt_glossary = None
        self._pending_second_half = None
        self.btn_second_half.pack_forget()
        self.queue.clear()
        self._active_queue_item = None
        self._update_queue_button()

        try:
            shutil.rmtree(target_dir)
        except Exception as exc:
            self.dir_project = target_dir
            messagebox.showerror(
                "Ошибка удаления проекта",
                "Не удалось удалить папку проекта (возможно, какой-то файл открыт в Word или другой программе):\n"
                f"{exc}",
            )
            return

        if settings.get("last_project") == name:
            settings.set("last_project", "")

        self._loading_draft = True
        try:
            self.txt_raw.delete("1.0", tk.END)
            self.txt_response.delete("1.0", tk.END)
            self.ent_chapter.delete(0, tk.END)
            self._update_raw_stats()
        finally:
            self._loading_draft = False

        self.scan_projects()
        self.set_status(f"Проект «{name}» удалён.")
        messagebox.showinfo("Готово", f"Проект «{name}» успешно удалён.")

    # --- SUB-WINDOWS ---

    def open_current_folder(self) -> None:
        if not self.dir_project:
            return
        open_path_in_os(get_translations_dir(self.dir_project))

    def open_glossary_editor(self) -> None:
        if not self.dir_project:
            messagebox.showinfo("Инфо", "Сначала выберите или создайте проект.")
            return
        win = GlossaryEditor(self.root, self.dir_project)
        win.bind("<Destroy>", lambda e: self.root.after(50, self._update_project_badge) if e.widget == win else None)
        self._register_child(win)

    def open_chapters_manager(self) -> None:
        if not self.dir_project:
            messagebox.showinfo("Инфо", "Сначала выберите или создайте проект.")
            return
        win = ChaptersManagerDialog(
            self.root,
            self.dir_project,
            on_changed=lambda: (self.update_next_chapter(), self._update_project_badge()),
        )
        self._register_child(win)

    def open_global_prompt_editor(self) -> None:
        ensure_global_prompt_file(GLOBAL_PROMPT_FILE)
        win = TextFileEditor(self.root, GLOBAL_PROMPT_FILE, title="Системный Промпт (Глобальный)")
        self._register_child(win)

    def open_api_settings(self) -> None:
        APISettingsDialog(self.root)

    # --- CHAPTER NUMBERS ---

    def change_chapter_num(self, delta: int) -> None:
        try:
            val = int(self.ent_chapter.get().strip())
        except ValueError:
            val = 1
        new_val = max(1, val + delta)
        self.ent_chapter.delete(0, tk.END)
        self.ent_chapter.insert(0, str(new_val))

    def update_next_chapter(self) -> None:
        if not self.dir_project:
            return
        latest, nxt = get_latest_and_next_chapter(self.dir_project)
        self.lbl_last_chapter.config(text=f"Сущ: {latest}")
        self.ent_chapter.delete(0, tk.END)
        self.ent_chapter.insert(0, str(nxt))

    def delete_latest_chapter(self) -> None:
        if not self.dir_project:
            return
        latest, _ = get_latest_and_next_chapter(self.dir_project)
        if latest == 0:
            messagebox.showinfo("Инфо", "В проекте пока нет сохранённых глав.")
            return
        if not messagebox.askyesno("Подтверждение", f"Удалить все файлы главы {latest} (TXT и DOCX)?"):
            return
        try:
            deleted = delete_chapter_files(self.dir_project, latest)
            self.update_next_chapter()
            self._update_project_badge()
            self.set_status(f"Удалена глава {latest} ({len(deleted)} файл(а)).")
            messagebox.showinfo("Удалено", f"Глава {latest} удалена ({', '.join(deleted)}).")
        except Exception as exc:
            messagebox.showerror("Ошибка удаления", str(exc))

    # --- SAFE CLIPBOARD MONITORING ---

    def _stop_monitoring(self) -> None:
        self.monitoring = False
        if self._monitor_after_id is not None:
            try:
                self.root.after_cancel(self._monitor_after_id)
            except tk.TclError:
                pass
            self._monitor_after_id = None
        if hasattr(self, "btn_monitor"):
            self.btn_monitor.config(text="📡 Жду ответа из буфера...", style="Monitor.TButton")

    def toggle_monitoring(self, force_start: bool = False) -> None:
        if self.monitoring and not force_start:
            self._stop_monitoring()
            self.set_status("Мониторинг буфера обмена остановлен.")
            return

        self._stop_monitoring()
        self.monitoring = True
        self._last_clipboard = self._clipboard_get()
        self.btn_monitor.config(text="⏹ СТОП МОНИТОРИНГ (ОЖИДАНИЕ...)", style="MonitorActive.TButton")
        self.set_status("Мониторинг буфера активен — скопируйте ответ ИИ с [UPDATED_GLOSSARY]...")
        self._monitor_after_id = self.root.after(700, self._check_clipboard_loop)

    def _looks_like_our_prompt(self, text: str) -> bool:
        return ("### ИСХОДНЫЙ ТЕКСТ:" in text and "# SYSTEM INSTRUCTION" in text) or (
            self._last_copied_prompt is not None and text == self._last_copied_prompt
        )

    def _check_clipboard_loop(self) -> None:
        self._monitor_after_id = None
        if not self.monitoring:
            return
        try:
            content = self._clipboard_get()
            if (
                content
                and content != self._last_clipboard
                and "UPDATED_GLOSSARY" in content.upper()
                and not self._looks_like_our_prompt(content)
            ):
                self._stop_monitoring()
                self.txt_response.delete("1.0", tk.END)
                self.txt_response.insert("1.0", content)
                self.root.deiconify()
                self.root.attributes("-topmost", True)
                self.root.after_idle(self.root.attributes, "-topmost", False)
                self.process_response()
                return
        except Exception:
            pass
        if self.monitoring:
            self._monitor_after_id = self.root.after(700, self._check_clipboard_loop)

    # --- PROMPT GENERATION & FILTER PREVIEW ---

    def _current_chapter_int(self) -> int:
        try:
            return max(1, int(self.ent_chapter.get().strip()))
        except ValueError:
            return 1

    def preview_filter(self) -> None:
        if not self.dir_project:
            messagebox.showwarning("Внимание", "Сначала выберите проект.")
            return
        raw = self.txt_raw.get("1.0", "end-1c").strip()
        if not raw:
            messagebox.showwarning("Внимание", "Введите исходный текст главы для проверки фильтра.")
            return

        full_glos = load_glossary(self.dir_project)
        res = filter_glossary(
            raw,
            full_glos,
            smart_filter=bool(self.var_smart_filter.get()),
            enable_condensed=True,
            enable_fuzzy=bool(self.var_fuzzy.get()),
            enable_partial=bool(self.var_partial.get()),
        )
        self.set_status(
            f"Фильтр ({res.backend}): найдено {res.matched_count}/{res.total_terms} за {res.elapsed_ms:.2f} мс"
        )
        FilterPreviewDialog(self.root, res)

    def _show_autoclose_notification(self, title: str, message: str) -> None:
        popup = tk.Toplevel(self.root)
        popup.title(title)
        center_toplevel(popup, self.root, 400, 170)
        popup.configure(bg=current_colors()["bg"])

        frame = ttk.Frame(popup, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=message, justify="center", wraplength=360).pack(pady=(4, 16))
        ttk.Button(frame, text="ОК", command=popup.destroy, style="Accent.TButton").pack()

        def on_focus_out(_event: tk.Event) -> None:
            try:
                if popup.winfo_exists() and popup.focus_displayof() is None:
                    popup.destroy()
            except tk.TclError:
                pass

        popup.bind("<FocusOut>", on_focus_out)
        popup.focus_force()

    def generate_prompt(self, silent_popup: bool = False) -> None:
        if not self.dir_project:
            messagebox.showwarning("Внимание", "Сначала выберите или создайте проект.")
            return
        raw = self.txt_raw.get("1.0", "end-1c").strip()
        if not raw:
            messagebox.showwarning("Внимание", "Введите исходный текст главы!")
            return

        ctx_mode = CONTEXT_MODES.get(self.var_context_mode.get(), "tail_3000")
        built = build_translation_prompt(
            self.dir_project,
            raw,
            self._current_chapter_int(),
            smart_filter=bool(self.var_smart_filter.get()),
            enable_condensed=True,
            enable_fuzzy=bool(self.var_fuzzy.get()),
            enable_partial=bool(self.var_partial.get()),
            context_mode=ctx_mode,
            use_story_memory=bool(settings.get("use_story_memory", True)),
        )

        self._last_copied_prompt = built.full_prompt
        self._last_prompt_glossary = built.filter_result.filtered_glossary
        self._clipboard_set(built.full_prompt)
        self.toggle_monitoring(force_start=True)

        flt = built.filter_result
        ctx_info = f" | Контекст: {built.context_chars:,} симв." if built.context_chars else ""
        self.set_status(
            f"Промпт скопирован ({len(built.full_prompt):,} симв.) | "
            f"Терминов: {flt.matched_count}/{flt.total_terms} за {flt.elapsed_ms:.2f} мс ({flt.backend}){ctx_info}"
        )
        if not silent_popup:
            self._show_autoclose_notification(
                "Промпт готов",
                f"Промпт скопирован в буфер обмена!\n"
                f"Мониторинг ответа запущен.\n\n"
                f"Терминов: {flt.matched_count} из {flt.total_terms} ({flt.elapsed_ms:.2f} мс, {flt.backend})",
            )

    # --- STREAMING LLM API TRANSLATION + CANCEL ---

    def _ensure_api_configured(self) -> LLMConfig | None:
        base_url = str(settings.get("api_base_url", "")).strip()
        api_key = str(settings.get("api_key", "")).strip()
        model = str(settings.get("api_model", "")).strip()
        if not base_url or not model or ("localhost" not in base_url and "127.0.0.1" not in base_url and not api_key):
            if messagebox.askyesno(
                "Настройка API",
                "Параметры LLM API ещё не заполнены (URL / ключ / модель). Открыть настройки API?",
            ):
                self.open_api_settings()
            return None
        return LLMConfig(
            base_url=base_url,
            api_key=api_key,
            model=model,
            temperature=float(settings.get("api_temperature", 0.4)),
            timeout=int(settings.get("api_timeout", 180)),
        )

    def translate_via_api(self, batch_mode: bool = False) -> None:
        if self._api_busy:
            # Act as Cancel button!
            self._batch_running = False
            if self._api_cancel_event:
                self._api_cancel_event.set()
            self.set_status("⏹ Отмена запроса к API...")
            return

        if not self.dir_project:
            messagebox.showwarning("Внимание", "Сначала выберите проект.")
            return
        raw = self.txt_raw.get("1.0", "end-1c").strip()
        if not raw:
            messagebox.showwarning("Внимание", "Введите исходный текст главы!")
            return

        cfg = self._ensure_api_configured()
        if cfg is None:
            return

        ctx_mode = CONTEXT_MODES.get(self.var_context_mode.get(), "tail_3000")
        built = build_translation_prompt(
            self.dir_project,
            raw,
            self._current_chapter_int(),
            smart_filter=bool(self.var_smart_filter.get()),
            enable_condensed=True,
            enable_fuzzy=bool(self.var_fuzzy.get()),
            enable_partial=bool(self.var_partial.get()),
            context_mode=ctx_mode,
            use_story_memory=bool(settings.get("use_story_memory", True)),
        )
        self._last_prompt_glossary = built.filter_result.filtered_glossary

        self._api_busy = True
        cancel_event = threading.Event()
        self._api_cancel_event = cancel_event
        self.btn_api_translate.config(text="⏹ Отмена", style="Danger.TButton")
        self.txt_response.delete("1.0", tk.END)
        self.set_status(
            f"⏳ Стриминг ответа от {cfg.model}... (терминов: {built.filter_result.matched_count}/{built.filter_result.total_terms})"
        )

        # Buffered UI chunk flushing so rapid SSE tokens don't flood Tk event queue
        chunk_buf: list[str] = []
        buf_lock = threading.Lock()
        flush_scheduled = [False]

        def flush_chunks() -> None:
            with buf_lock:
                text = "".join(chunk_buf)
                chunk_buf.clear()
                flush_scheduled[0] = False
            if text:
                self.txt_response.insert(tk.END, text)
                self.txt_response.see(tk.END)

        def on_chunk(piece: str) -> None:
            with buf_lock:
                chunk_buf.append(piece)
                need_sched = not flush_scheduled[0]
                if need_sched:
                    flush_scheduled[0] = True
            if need_sched:
                self.root.after(40, flush_chunks)

        def worker() -> None:
            try:
                resp = stream_chat_completion(
                    cfg,
                    built.system_part,
                    built.user_part,
                    on_chunk=on_chunk,
                    cancel_event=cancel_event,
                )
                if resp.cancelled:
                    self.root.after(0, self._on_api_error, "Запрос к API отменён пользователем.", batch_mode)
                    return
                self.root.after(
                    0,
                    self._on_api_success,
                    resp.content,
                    resp.prompt_tokens,
                    resp.completion_tokens,
                    batch_mode,
                )
            except LLMClientError as exc:
                self.root.after(0, self._on_api_error, str(exc), batch_mode)
            except Exception as exc:
                self.root.after(0, self._on_api_error, f"Непредвиденная ошибка: {exc}", batch_mode)

        threading.Thread(target=worker, daemon=True).start()

    def _on_api_success(
        self, content: str, p_tok: int | None, c_tok: int | None, batch_mode: bool = False
    ) -> None:
        self._api_busy = False
        self._api_cancel_event = None
        self.btn_api_translate.config(text="🤖 Через API", style="TButton")
        self.txt_response.delete("1.0", tk.END)
        self.txt_response.insert("1.0", content)
        tok_str = f" (токены: {p_tok or '?'} -> {c_tok or '?'})" if (p_tok or c_tok) else ""
        self.set_status(f"Ответ от API получен{tok_str}. Проверка и сохранение...")

        if batch_mode:
            # In automated batch mode: auto-fix minor leaks, auto-apply glossary, save silently, advance
            fixed, _ = auto_fix_translation(content)
            if fixed != content:
                self.txt_response.delete("1.0", tk.END)
                self.txt_response.insert("1.0", fixed)
            saved = self.process_response(silent_batch=True)
            if saved and self._batch_running:
                self.root.after(300, self._run_next_batch_api_item)
            else:
                self._batch_running = False
        else:
            self.process_response()

    def _on_api_error(self, err_msg: str, batch_mode: bool = False) -> None:
        self._api_busy = False
        self._api_cancel_event = None
        self._batch_running = False
        self.btn_api_translate.config(text="🤖 Через API", style="TButton")
        if self._active_queue_item and self._active_queue_item.status == "В работе":
            self._active_queue_item.status = "Ошибка"
            self._update_queue_button()
        self.set_status(f"API: {err_msg[:120]}")
        if "отменён" not in err_msg.lower():
            messagebox.showerror("Ошибка LLM API", err_msg)

    # --- AUTO-FIX & PROCESS RESPONSE ---

    def run_manual_autofix(self) -> None:
        text = self.txt_response.get("1.0", "end-1c")
        if not text.strip():
            self.set_status("Поле ответа ИИ пустое — нечего исправлять.")
            return
        fixed, fixes = auto_fix_translation(text)
        if not fixes:
            self.set_status("✨ Авто-фикс: текст уже чистый, проблем не найдено.")
            return
        self.txt_response.delete("1.0", tk.END)
        self.txt_response.insert("1.0", fixed)
        self._schedule_draft_save()
        self.set_status("✨ Авто-фикс выполнен: " + "; ".join(fixes))

    def process_response(self, silent_batch: bool = False) -> bool:
        if not self.dir_project:
            return False
        res = self.txt_response.get("1.0", "end-1c").strip()
        if not res:
            if not silent_batch:
                messagebox.showwarning("Внимание", "Поле ответа ИИ пустое.")
            return False

        chap = self.ent_chapter.get().strip() or "1"
        parsed = parse_ai_response(res)

        if not parsed.has_marker and not silent_batch:
            if not messagebox.askyesno(
                "Нет блока глоссария",
                "В ответе не найден блок [UPDATED_GLOSSARY].\n"
                "Сохранить только текст главы без обновления глоссария?",
            ):
                return False

        # QA validation before saving (including Glossary Consistency QA)
        if self.var_qa_check.get() and not silent_batch:
            qa_issues = validate_translation_qa(
                parsed.translation_text, used_glossary=self._last_prompt_glossary
            )
            if qa_issues:
                qa_dlg = QAWarningDialog(self.root, qa_issues)
                self.root.wait_window(qa_dlg)
                if qa_dlg.action == "autofix":
                    fixed, fixes = auto_fix_translation(res)
                    self.txt_response.delete("1.0", tk.END)
                    self.txt_response.insert("1.0", fixed)
                    if fixes:
                        self.set_status("✨ Авто-фикс: " + "; ".join(fixes))
                    return self.process_response(silent_batch=False)
                if qa_dlg.action != "proceed":
                    self.set_status("Сохранение отменено для исправления QA-замечаний.")
                    return False

        applied_terms = 0
        if parsed.has_marker:
            if parsed.json_error:
                if not silent_batch:
                    messagebox.showwarning(
                        "Ошибка JSON глоссария",
                        f"{parsed.json_error}\n\nТекст главы всё равно будет сохранён.",
                    )
            elif parsed.parsed_glossary:
                current_glos = load_glossary(self.dir_project)
                changes = compute_glossary_diff(current_glos, parsed.parsed_glossary)

                if changes:
                    should_apply = True
                    if self.var_confirm_glos.get() and not silent_batch:
                        dlg = GlossaryDiffDialog(self.root, changes)
                        self.root.wait_window(dlg)
                        should_apply = dlg.accepted

                    if should_apply:
                        updated_glos, applied_terms = apply_glossary_changes(current_glos, changes)
                        if applied_terms > 0:
                            backup_glossary(self.dir_project, chapter_label=chap)
                            save_glossary(self.dir_project, updated_glos)

        try:
            _raw_path, out_path = save_translated_chapter(
                self.dir_project, chap, parsed.translation_text
            )
            clear_draft(self.dir_project)
            self._last_prompt_glossary = None
            if self._active_queue_item is not None:
                self._active_queue_item.status = "Готово"
                self._active_queue_item = None
                self._update_queue_button()

            self.update_next_chapter()
            self._update_project_badge()
            if self.var_auto_clear.get() or silent_batch:
                self.txt_raw.delete("1.0", tk.END)
                self.txt_response.delete("1.0", tk.END)
                self._update_raw_stats()
            extra = f", глоссарий +{applied_terms}" if applied_terms else ""
            self.set_status(f"Глава {chap} сохранена ({os.path.basename(out_path)}{extra}).")

            # Clipboard conveyor mode: auto-load next chapter from queue & copy prompt
            if not silent_batch and self.var_conveyor.get() and self._next_pending_queue_item():
                self.load_next_from_queue(auto_prompt=True)
                self.set_status(
                    f"⚡ Конвейер: глава {chap} сохранена, следующая глава скопирована в буфер — жду ответ ИИ!"
                )
                return True

            if not silent_batch:
                messagebox.showinfo(
                    "Успех",
                    f"Глава {chap} сохранена!\n"
                    f"Файл: {os.path.basename(out_path)}\n"
                    f"Применено терминов в глоссарий: {applied_terms}",
                )
            return True
        except Exception as exc:
            if not silent_batch:
                messagebox.showerror("Ошибка сохранения главы", str(exc))
            return False
