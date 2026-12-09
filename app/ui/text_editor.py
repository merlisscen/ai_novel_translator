"""Reusable UTF-8 text editor window with Ctrl+S, dirty indicator, and optional DOCX rebuild."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Callable

from ..config import atomic_write_text, settings
from ..docx_exporter import HAS_DOCX, save_markdown_as_docx
from .utils import current_colors, setup_rus_hotkeys, style_text_widget


class TextFileEditor(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        filepath: str,
        title: str = "Текстовый редактор",
        docx_output_path: str | None = None,
        on_saved: Callable[[], None] | None = None,
        jump_to_line: int | None = None,
    ):
        super().__init__(parent)
        self.filepath = filepath
        self.base_title = f"{title}: {os.path.basename(filepath)}"
        self.docx_output_path = docx_output_path
        self.on_saved = on_saved
        self._dirty = False

        self.title(self.base_title)
        self.geometry(settings.get("text_editor_geometry", "880x640"))

        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])

        main_frame = ttk.Frame(self, padding=10)
        main_frame.pack(fill="both", expand=True)

        self.text_area = scrolledtext.ScrolledText(
            main_frame, font=("Consolas", 11), undo=True, wrap=tk.WORD
        )
        self.text_area.pack(fill="both", expand=True, pady=(0, 8))
        style_text_widget(self.text_area, self.colors)
        setup_rus_hotkeys(self.text_area)

        bottom = ttk.Frame(main_frame)
        bottom.pack(fill="x")

        self.lbl_info = ttk.Label(bottom, text="Символов: 0 | Строк: 0", style="Muted.TLabel")
        self.lbl_info.pack(side="left")

        ttk.Button(bottom, text="Закрыть", command=self.on_close).pack(side="right")
        if self.docx_output_path and HAS_DOCX:
            ttk.Button(
                bottom,
                text="💾 Сохранить + пересобрать DOCX",
                command=lambda: self.save_file(rebuild_docx=True),
                style="Success.TButton",
            ).pack(side="right", padx=(0, 8))
        else:
            ttk.Button(
                bottom,
                text="💾 Сохранить (Ctrl+S)",
                command=self.save_file,
                style="Success.TButton",
            ).pack(side="right", padx=(0, 8))

        self.load_file()
        if jump_to_line and jump_to_line > 0:
            self.after(30, lambda: self.goto_line(jump_to_line))

        self.text_area.bind("<<Modified>>", self._on_modified)
        self.bind("<Control-s>", lambda e: self.save_file(rebuild_docx=bool(self.docx_output_path)))
        self.bind("<Control-S>", lambda e: self.save_file(rebuild_docx=bool(self.docx_output_path)))
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def goto_line(self, line_num: int) -> None:
        idx = f"{line_num}.0"
        self.text_area.mark_set("insert", idx)
        self.text_area.see(idx)
        self.text_area.tag_remove("sel", "1.0", tk.END)
        self.text_area.tag_add("sel", idx, f"{line_num}.end")
        self.text_area.focus_set()

    def refresh_theme(self) -> None:
        self.colors = current_colors()
        self.configure(bg=self.colors["bg"])
        style_text_widget(self.text_area, self.colors)

    def _update_counters(self) -> None:
        content = self.text_area.get("1.0", "end-1c")
        lines = content.count("\n") + (1 if content else 0)
        self.lbl_info.config(text=f"Символов: {len(content):,} | Строк: {lines:,}")

    def _on_modified(self, _event: tk.Event | None = None) -> None:
        if self.text_area.edit_modified():
            self._dirty = True
            self.title(f"* {self.base_title}")
            self._update_counters()
            self.text_area.edit_modified(False)

    def load_file(self) -> None:
        if os.path.exists(self.filepath):
            try:
                with open(self.filepath, "r", encoding="utf-8") as f:
                    content = f.read()
                self.text_area.delete("1.0", tk.END)
                self.text_area.insert("1.0", content)
            except Exception as exc:
                messagebox.showerror("Ошибка", f"Не удалось открыть файл:\n{exc}", parent=self)
        else:
            self.text_area.delete("1.0", tk.END)
        self.text_area.edit_modified(False)
        self._dirty = False
        self.title(self.base_title)
        self._update_counters()

    def save_file(self, rebuild_docx: bool = False) -> bool:
        content = self.text_area.get("1.0", "end-1c")
        try:
            atomic_write_text(self.filepath, content)
            extra_msg = ""
            if rebuild_docx and self.docx_output_path and HAS_DOCX:
                save_markdown_as_docx(content, self.docx_output_path)
                extra_msg = f"\nDOCX обновлён: {os.path.basename(self.docx_output_path)}"
            self._dirty = False
            self.text_area.edit_modified(False)
            self.title(self.base_title)
            if self.on_saved:
                self.on_saved()
            messagebox.showinfo("Сохранено", f"Файл успешно сохранён!{extra_msg}", parent=self)
            return True
        except Exception as exc:
            messagebox.showerror("Ошибка", f"Не удалось сохранить файл:\n{exc}", parent=self)
            return False

    def on_close(self) -> None:
        if self._dirty:
            ans = messagebox.askyesnocancel(
                "Несохранённые изменения",
                "Есть несохранённые изменения. Сохранить перед закрытием?",
                parent=self,
            )
            if ans is None:
                return
            if ans and not self.save_file(rebuild_docx=bool(self.docx_output_path)):
                return
        settings.set("text_editor_geometry", self.geometry())
        self.destroy()
