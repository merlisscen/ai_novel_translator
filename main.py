#!/usr/bin/env python3
"""Entry point for AI Novel Translator v13.0."""

from __future__ import annotations

import os
import sys
import tkinter as tk

# Ensure package imports work regardless of current working directory
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app.ui.main_window import TranslatorApp


def main() -> None:
    root = tk.Tk()
    TranslatorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
