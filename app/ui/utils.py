"""UI helpers: Russian-layout hotkeys, unified TTK theming, OS folder open."""

from __future__ import annotations

import os
import platform
import subprocess
import tkinter as tk
from tkinter import ttk

from ..config import THEMES, settings


def current_theme_name() -> str:
    name = settings.get("theme", "light")
    return name if name in THEMES else "light"


def current_colors() -> dict[str, str]:
    return THEMES[current_theme_name()]


def setup_rus_hotkeys(widget: tk.Widget) -> None:
    """Fix Ctrl+C/V/X/A/Z/Y when Windows keyboard layout is Russian/non-Latin."""

    def _on_ctrl_key(event: tk.Event) -> str | None:
        # Only intercept when keysym is NOT already standard Latin
        ks = (event.keysym or "").lower()
        if ks in ("c", "v", "x", "a", "z", "y", "s"):
            return None

        # Windows virtual keycodes for Latin letters
        key_map = {
            67: "<<Copy>>",
            86: "<<Paste>>",
            88: "<<Cut>>",
            65: "<<SelectAll>>",
            90: "<<Undo>>",
            89: "<<Redo>>",
        }
        virtual_ev = key_map.get(event.keycode)
        if virtual_ev:
            try:
                if virtual_ev == "<<SelectAll>>":
                    if isinstance(widget, tk.Text):
                        widget.tag_add("sel", "1.0", "end-1c")
                    elif isinstance(widget, (tk.Entry, ttk.Entry)):
                        widget.selection_range(0, tk.END)
                else:
                    widget.event_generate(virtual_ev)
            except tk.TclError:
                pass
            return "break"
        return None

    widget.bind("<Control-Key>", _on_ctrl_key, add="+")


def style_text_widget(widget: tk.Text, colors: dict[str, str] | None = None) -> None:
    c = colors or current_colors()
    widget.configure(
        bg=c["text_bg"],
        fg=c["text_fg"],
        insertbackground=c["fg"],
        selectbackground=c["accent"],
        selectforeground="#ffffff",
    )


def apply_ttk_theme(root: tk.Tk | tk.Toplevel, theme_name: str | None = None) -> dict[str, str]:
    """Configure all TTK widget styles consistently for light/dark themes."""
    t_name = theme_name or current_theme_name()
    c = THEMES[t_name]

    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["entry_bg"])
    style.configure("TLabel", background=c["bg"], foreground=c["fg"])
    style.configure("Muted.TLabel", background=c["bg"], foreground=c["muted_fg"])
    style.configure("Status.TLabel", background=c["status_bg"], foreground=c["fg"], padding=(8, 3))
    style.configure("TFrame", background=c["bg"])
    style.configure("Status.TFrame", background=c["status_bg"])
    style.configure("TLabelframe", background=c["bg"], foreground=c["fg"], bordercolor=c["btn_bg"])
    style.configure("TLabelframe.Label", background=c["bg"], foreground=c["accent"], font=("Segoe UI", 9, "bold"))

    style.configure("TButton", background=c["btn_bg"], foreground=c["fg"], borderwidth=0, padding=(8, 4))
    style.map(
        "TButton",
        background=[("active", c["btn_hover"]), ("disabled", c["bg"])],
        foreground=[("disabled", c["muted_fg"])],
    )

    style.configure("Accent.TButton", background=c["accent"], foreground="#ffffff", padding=(10, 5))
    style.map("Accent.TButton", background=[("active", c["accent_hover"]), ("disabled", c["btn_bg"])])

    style.configure("Success.TButton", background=c["success"], foreground="#ffffff", padding=(10, 5))
    style.map("Success.TButton", background=[("active", c["success_hover"]), ("disabled", c["btn_bg"])])

    style.configure("Danger.TButton", background=c["danger"], foreground="#ffffff", padding=(8, 4))
    style.map("Danger.TButton", background=[("active", c["danger_hover"])])

    style.configure("Monitor.TButton", background=c["monitor_bg"], foreground=c["monitor_fg"], padding=(10, 4))
    style.map("Monitor.TButton", background=[("active", c["accent"])], foreground=[("active", "#ffffff")])

    style.configure("MonitorActive.TButton", background=c["warning"], foreground="#ffffff", padding=(10, 4))
    style.map("MonitorActive.TButton", background=[("active", c["danger"])])

    style.configure("TEntry", fieldbackground=c["entry_bg"], foreground=c["fg"], insertcolor=c["fg"])
    style.configure("TSpinbox", fieldbackground=c["entry_bg"], foreground=c["fg"], arrowcolor=c["fg"])

    style.configure(
        "Vertical.TScrollbar",
        gripcount=0,
        background=c["scroll_bg"],
        troughcolor=c["scroll_trough"],
        borderwidth=0,
        relief="flat",
        arrowcolor=c["fg"],
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("pressed", c["scroll_active"]), ("active", c["scroll_active"])],
    )

    style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"])
    style.map(
        "TCheckbutton",
        background=[("active", c["bg"])],
        foreground=[("active", c["accent"])],
        indicatorcolor=[("selected", c["accent"]), ("pressed", c["accent"])],
    )

    combo_fg = "#ffffff" if t_name == "dark" else c["fg"]
    style.configure(
        "TCombobox",
        fieldbackground=c["entry_bg"],
        background=c["btn_bg"],
        foreground=combo_fg,
        arrowcolor=c["fg"],
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", c["entry_bg"]), ("disabled", c["bg"])],
        foreground=[("readonly", combo_fg), ("disabled", c["muted_fg"])],
        background=[("readonly", c["btn_bg"]), ("active", c["btn_hover"])],
    )

    root.option_add("*TCombobox*Listbox.background", c["entry_bg"])
    root.option_add("*TCombobox*Listbox.foreground", combo_fg)
    root.option_add("*TCombobox*Listbox.selectBackground", c["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    style.configure(
        "Treeview",
        background=c["text_bg"],
        foreground=c["text_fg"],
        fieldbackground=c["text_bg"],
        rowheight=24,
    )
    style.map("Treeview", background=[("selected", c["accent"])], foreground=[("selected", "#ffffff")])
    style.configure("Treeview.Heading", background=c["btn_bg"], foreground=c["fg"], relief="flat")
    style.map("Treeview.Heading", background=[("active", c["accent"])], foreground=[("active", "#ffffff")])

    root.configure(bg=c["bg"])
    return c


def center_toplevel(win: tk.Toplevel, parent: tk.Misc, width: int, height: int) -> None:
    try:
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        x = max(20, px + (pw - width) // 2)
        y = max(20, py + (ph - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")
    except Exception:
        win.geometry(f"{width}x{height}")


def open_path_in_os(path: str) -> None:
    abs_path = os.path.abspath(path)
    if platform.system() == "Windows":
        os.startfile(abs_path)  # type: ignore[attr-defined]
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", abs_path])
    else:
        subprocess.Popen(["xdg-open", abs_path])
