#!/usr/bin/env python3
"""Hot-updatable EXE launcher for AI Novel Translator.

When frozen into AINovelTranslator.exe via PyInstaller (--exclude-module app),
this launcher bundles Python + stdlib + pyperclip + python-docx inside the EXE
while loading the live `app/` package from disk right next to the EXE.
That way, ZIP updates from Downloads apply immediately without rebuilding the EXE!
"""

from __future__ import annotations

# --- Explicit imports so PyInstaller bundles all runtime dependencies ---
import base64  # noqa: F401
import collections  # noqa: F401
import copy  # noqa: F401
import csv  # noqa: F401
import ctypes  # noqa: F401
import dataclasses  # noqa: F401
import datetime  # noqa: F401
import functools  # noqa: F401
import glob  # noqa: F401
import hashlib  # noqa: F401
import html  # noqa: F401
import importlib
import io  # noqa: F401
import itertools  # noqa: F401
import json  # noqa: F401
import math  # noqa: F401
import os
import pathlib  # noqa: F401
import platform  # noqa: F401
import random  # noqa: F401
import re  # noqa: F401
import shutil  # noqa: F401
import subprocess  # noqa: F401
import sys
import tempfile  # noqa: F401
import threading  # noqa: F401
import time  # noqa: F401
import tkinter as tk
import traceback
import typing  # noqa: F401
import unicodedata  # noqa: F401
import urllib.error  # noqa: F401
import urllib.request  # noqa: F401
import uuid  # noqa: F401
import xml.etree.ElementTree  # noqa: F401
import zipfile  # noqa: F401
from tkinter import filedialog, messagebox, scrolledtext, ttk  # noqa: F401

if sys.platform == "win32":
    import winreg  # noqa: F401

try:
    import pyperclip  # noqa: F401
except ImportError:
    pass

try:
    import docx  # noqa: F401
    import docx.oxml  # noqa: F401
    import docx.oxml.ns  # noqa: F401
    import docx.shared  # noqa: F401
except ImportError:
    pass


def _resolve_base_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    base_dir = _resolve_base_dir()
    app_dir = os.path.join(base_dir, "app")

    if not os.path.isdir(app_dir):
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "AI Novel Translator — ошибка запуска",
            f"Рядом с программой не найдена папка 'app':\n{app_dir}\n\n"
            "Убедитесь, что AINovelTranslator.exe находится в корневой папке проекта рядом с папкой app/.",
        )
        root.destroy()
        sys.exit(1)

    if base_dir not in sys.path:
        sys.path.insert(0, base_dir)

    try:
        mod = importlib.import_module("app.ui.main_window")
        root = tk.Tk()
        ico_path = os.path.join(base_dir, "native", "app_icon.ico")
        if os.path.isfile(ico_path) and sys.platform == "win32":
            try:
                root.iconbitmap(ico_path)
            except Exception:
                pass
        mod.TranslatorApp(root)
        root.mainloop()
    except Exception:
        err = traceback.format_exc()
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("AI Novel Translator — критическая ошибка", err)
        root.destroy()
        sys.exit(1)


if __name__ == "__main__":
    main()
