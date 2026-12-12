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


_CHECKBOX_ELEM = "Modern.Checkbutton.indicator"


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    h = hx.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _blend_rgb(bg: tuple[int, int, int], fg: tuple[int, int, int], alpha: float) -> str:
    a = 0.0 if alpha < 0.0 else (1.0 if alpha > 1.0 else alpha)
    r = int(bg[0] + (fg[0] - bg[0]) * a + 0.5)
    g = int(bg[1] + (fg[1] - bg[1]) * a + 0.5)
    b = int(bg[2] + (fg[2] - bg[2]) * a + 0.5)
    return f"#{r:02x}{g:02x}{b:02x}"


def _dist_to_segment(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    vx, vy = x2 - x1, y2 - y1
    wx, wy = px - x1, py - y1
    c1 = vx * wx + vy * wy
    if c1 <= 0.0:
        return (wx * wx + wy * wy) ** 0.5
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        dx, dy = px - x2, py - y2
        return (dx * dx + dy * dy) ** 0.5
    t = c1 / c2
    bx, by = x1 + t * vx, y1 + t * vy
    dx, dy = px - bx, py - by
    return (dx * dx + dy * dy) ** 0.5


def _paint_checkbox_image(
    img: tk.PhotoImage,
    *,
    bg_hex: str,
    fill_hex: str,
    border_hex: str,
    checked: bool,
    check_hex: str = "#ffffff",
) -> None:
    w, h = 22, 18
    bg = _hex_to_rgb(bg_hex)
    fill = _hex_to_rgb(fill_hex)
    border = _hex_to_rgb(border_hex)
    chk = _hex_to_rgb(check_hex)

    row_strs: list[str] = []
    trans_coords: list[tuple[int, int]] = []
    for y in range(h):
        row: list[str] = []
        for x in range(w):
            if x >= 18:
                row.append(bg_hex)
                trans_coords.append((x, y))
                continue
            dx = abs(x - 8.5) - 3.5
            dy = abs(y - 8.5) - 3.5
            dist = (max(dx, 0.0) ** 2 + max(dy, 0.0) ** 2) ** 0.5 + min(max(dx, dy), 0.0) - 4.0

            if dist > 0.6:
                row.append(bg_hex)
                trans_coords.append((x, y))
                continue

            if checked:
                if dist > -0.6:
                    row.append(_blend_rgb(bg, fill, (0.6 - dist) / 1.2))
                else:
                    d1 = _dist_to_segment(x, y, 4.6, 8.8, 7.5, 11.7)
                    d2 = _dist_to_segment(x, y, 7.5, 11.7, 12.9, 5.7)
                    dt = min(d1, d2)
                    if dt <= 0.65:
                        row.append(check_hex)
                    elif dt < 1.65:
                        row.append(_blend_rgb(fill, chk, (1.65 - dt) / 1.0))
                    else:
                        row.append(fill_hex)
            else:
                if dist > -0.6:
                    row.append(_blend_rgb(bg, border, (0.6 - dist) / 1.2))
                elif dist >= -1.7:
                    row.append(border_hex)
                elif dist > -2.5:
                    row.append(_blend_rgb(fill, border, (dist + 2.5) / 0.8))
                else:
                    row.append(fill_hex)
        row_strs.append("{" + " ".join(row) + "}")

    img.put(" ".join(row_strs), to=(0, 0))
    for tx, ty in trans_coords:
        img.transparency_set(tx, ty, True)


def _configure_modern_checkbuttons(
    style: ttk.Style, root: tk.Tk | tk.Toplevel, theme_name: str, c: dict[str, str]
) -> None:
    holder = style.master or root
    imgs: dict[str, tk.PhotoImage] | None = getattr(holder, "_modern_cb_images", None)
    if imgs is None:
        imgs = {
            name: tk.PhotoImage(master=holder, width=22, height=18)
            for name in ("off", "off_hover", "on", "on_hover", "off_dis", "on_dis")
        }
        setattr(holder, "_modern_cb_images", imgs)

    if theme_name == "dark":
        off_fill, off_border = c["entry_bg"], "#6b7280"
        off_h_fill, off_h_border = "#383d47", c["accent"]
        dis_off_fill, dis_off_border = "#2b2d30", "#4b5563"
        dis_on_fill, dis_on_chk = "#2b4a70", "#9ca3af"
    else:
        off_fill, off_border = c["entry_bg"], "#94a3b8"
        off_h_fill, off_h_border = "#eff6ff", c["accent"]
        dis_off_fill, dis_off_border = "#e2e8f0", "#cbd5e1"
        dis_on_fill, dis_on_chk = "#93c5fd", "#f8fafc"

    _paint_checkbox_image(
        imgs["off"], bg_hex=c["bg"], fill_hex=off_fill, border_hex=off_border, checked=False
    )
    _paint_checkbox_image(
        imgs["off_hover"], bg_hex=c["bg"], fill_hex=off_h_fill, border_hex=off_h_border, checked=False
    )
    _paint_checkbox_image(
        imgs["on"], bg_hex=c["bg"], fill_hex=c["accent"], border_hex=c["accent"], checked=True
    )
    _paint_checkbox_image(
        imgs["on_hover"],
        bg_hex=c["bg"],
        fill_hex=c["accent_hover"],
        border_hex=c["accent_hover"],
        checked=True,
    )
    _paint_checkbox_image(
        imgs["off_dis"], bg_hex=c["bg"], fill_hex=dis_off_fill, border_hex=dis_off_border, checked=False
    )
    _paint_checkbox_image(
        imgs["on_dis"],
        bg_hex=c["bg"],
        fill_hex=dis_on_fill,
        border_hex=dis_on_fill,
        checked=True,
        check_hex=dis_on_chk,
    )

    try:
        if _CHECKBOX_ELEM not in style.element_names():
            style.element_create(
                _CHECKBOX_ELEM,
                "image",
                str(imgs["off"]),
                ("disabled", "selected", str(imgs["on_dis"])),
                ("disabled", str(imgs["off_dis"])),
                ("selected", "active", str(imgs["on_hover"])),
                ("selected", str(imgs["on"])),
                ("active", str(imgs["off_hover"])),
                sticky="w",
            )
        style.layout(
            "TCheckbutton",
            [
                (
                    "Checkbutton.padding",
                    {
                        "sticky": "nswe",
                        "children": [
                            (_CHECKBOX_ELEM, {"side": "left", "sticky": ""}),
                            (
                                "Checkbutton.focus",
                                {
                                    "side": "left",
                                    "sticky": "w",
                                    "children": [("Checkbutton.label", {"sticky": "nswe"})],
                                },
                            ),
                        ],
                    },
                )
            ],
        )
    except tk.TclError:
        pass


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

    _configure_modern_checkbuttons(style, root, t_name, c)
    style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"], padding=(2, 3))
    style.map(
        "TCheckbutton",
        background=[("active", c["bg"])],
        foreground=[("active", c["accent"]), ("disabled", c["muted_fg"])],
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


class ToolTip:
    """Theme-aware hover tooltip that appears after delay_ms (default 2 seconds)."""

    def __init__(self, widget: tk.Widget, text: str, delay_ms: int = 2000) -> None:
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self._after_id: str | None = None
        self._tip_win: tk.Toplevel | None = None
        self._x_root: int = 0
        self._y_root: int = 0

        widget.bind("<Enter>", self._on_enter, add="+")
        widget.bind("<Motion>", self._on_motion, add="+")
        widget.bind("<Leave>", self._on_leave, add="+")
        widget.bind("<ButtonPress>", self._on_leave, add="+")
        widget.bind("<Destroy>", self._on_leave, add="+")

    def _on_enter(self, event: tk.Event) -> None:
        self._x_root = event.x_root
        self._y_root = event.y_root
        self._cancel_timer()
        try:
            self._after_id = self.widget.after(self.delay_ms, self._show)
        except tk.TclError:
            pass

    def _on_motion(self, event: tk.Event) -> None:
        self._x_root = event.x_root
        self._y_root = event.y_root

    def _on_leave(self, _event: tk.Event | None = None) -> None:
        self._cancel_timer()
        self._hide()

    def _cancel_timer(self) -> None:
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _hide(self) -> None:
        if self._tip_win is not None:
            try:
                self._tip_win.destroy()
            except tk.TclError:
                pass
            self._tip_win = None

    def _show(self) -> None:
        self._after_id = None
        try:
            if not self.widget.winfo_exists() or not self.widget.winfo_viewable():
                return
            px, py = self.widget.winfo_pointerxy()
            wx = self.widget.winfo_rootx()
            wy = self.widget.winfo_rooty()
            ww = self.widget.winfo_width()
            wh = self.widget.winfo_height()
            if not (wx <= px <= wx + ww and wy <= py <= wy + wh):
                return
        except tk.TclError:
            return

        self._hide()
        c = current_colors()
        tw = tk.Toplevel(self.widget)
        self._tip_win = tw
        tw.wm_overrideredirect(True)
        try:
            tw.wm_attributes("-topmost", True)
        except tk.TclError:
            pass

        bg = "#2b2d30" if current_theme_name() == "dark" else "#ffffff"
        outer = tk.Frame(tw, bg=c["accent"], bd=0, padx=1, pady=1)
        outer.pack(fill="both", expand=True)
        inner = tk.Frame(outer, bg=bg, padx=10, pady=7)
        inner.pack(fill="both", expand=True)

        parts = self.text.split("\n", 1)
        if len(parts) == 2:
            tk.Label(
                inner,
                text=parts[0],
                bg=bg,
                fg=c["accent"],
                font=("Segoe UI", 9, "bold"),
                justify="left",
                anchor="w",
            ).pack(anchor="w", pady=(0, 3))
            tk.Label(
                inner,
                text=parts[1],
                bg=bg,
                fg=c["fg"],
                font=("Segoe UI", 9),
                justify="left",
                wraplength=340,
                anchor="w",
            ).pack(anchor="w")
        else:
            tk.Label(
                inner,
                text=self.text,
                bg=bg,
                fg=c["fg"],
                font=("Segoe UI", 9),
                justify="left",
                wraplength=340,
                anchor="w",
            ).pack(anchor="w")

        tw.update_idletasks()
        req_w = tw.winfo_reqwidth()
        req_h = tw.winfo_reqheight()
        sw = tw.winfo_screenwidth()
        sh = tw.winfo_screenheight()

        x = max(8, min(self._x_root + 14, sw - req_w - 12))
        y = self._y_root + 22
        if y + req_h > sh - 12:
            y = max(8, self._y_root - req_h - 10)
        tw.wm_geometry(f"+{x}+{y}")


def attach_tooltip(widget: tk.Widget, text: str, delay_ms: int = 2000) -> ToolTip:
    return ToolTip(widget, text, delay_ms=delay_ms)


def open_path_in_os(path: str) -> None:
    abs_path = os.path.abspath(path)
    if platform.system() == "Windows":
        os.startfile(abs_path)  # type: ignore[attr-defined]
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", abs_path])
    else:
        subprocess.Popen(["xdg-open", abs_path])
