"""Local ZIP auto-updater: scans Downloads for newer release archives and applies safely."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import datetime

from . import APP_VERSION
from .config import BASE_DIR, settings

# Paths that MUST NEVER be overwritten or deleted during an update
PROTECTED_TOP_LEVEL = frozenset({
    "projects",
    "settings.json",
    "global_prompt_template.txt",
    "_update_backup",
    "glossary_filter.dll",
    "glossary_filter.so",
    "glossary_filter.dylib",
})

# Only update files matching these top-level entries inside the archive
ALLOWED_TOP_LEVEL = frozenset({
    "app",
    "native",
    "tests",
    "main.py",
    "launcher.py",
    "build_exe.bat",
    "requirements.txt",
    "README.md",
    "version.json",
})


@dataclass
class UpdateCandidate:
    zip_path: str
    version: str
    sha256: str
    mtime: float
    changelog: list[str] = field(default_factory=list)
    file_count: int = 0
    is_newer: bool = False


@dataclass
class UpdateApplyResult:
    applied_files: int
    backup_dir: str
    cpp_changed: bool
    new_version: str
    sha256: str


def parse_version_tuple(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(v))
    return tuple(int(x) for x in nums) if nums else (0,)


def get_downloads_dir() -> str:
    """Resolve user's Downloads folder reliably on Windows (including custom D:\\Downloads) and Unix."""
    if platform.system() == "Windows":
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
                expanded = os.path.expandvars(str(val))
                if os.path.isdir(expanded):
                    return expanded
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _detect_archive_prefix(names: list[str]) -> str:
    """Detect if archive wraps all files in a single root folder like 'ai_novel_translator/'."""
    clean = [n.replace("\\", "/") for n in names if n and not n.endswith("/")]
    if not clean:
        return ""
    first_parts = {n.split("/", 1)[0] for n in clean if "/" in n}
    if len(first_parts) == 1:
        only_root = next(iter(first_parts))
        if only_root not in ALLOWED_TOP_LEVEL:
            # Verify inner structure contains app/ or main.py
            prefix = only_root + "/"
            inner_tops = {
                n[len(prefix) :].split("/", 1)[0] for n in clean if n.startswith(prefix)
            }
            if "app" in inner_tops or "main.py" in inner_tops:
                return prefix
    return ""


def inspect_update_zip(zip_path: str, current_version: str = APP_VERSION) -> UpdateCandidate | None:
    """Inspect a candidate ZIP archive without extracting it. Returns None if not a valid update."""
    if not os.path.isfile(zip_path):
        return None
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            prefix = _detect_archive_prefix(names)

            valid_files = []
            version = ""
            changelog: list[str] = []

            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm = info.filename.replace("\\", "/")
                if prefix and not norm.startswith(prefix):
                    continue
                rel = norm[len(prefix) :] if prefix else norm
                if not rel or rel.startswith("/") or ".." in rel.split("/"):
                    continue
                top = rel.split("/", 1)[0]
                if top in ALLOWED_TOP_LEVEL:
                    valid_files.append(rel)

                if rel == "version.json":
                    try:
                        vdata = json.loads(zf.read(info).decode("utf-8"))
                        version = str(vdata.get("version", "")).strip()
                        if isinstance(vdata.get("changelog"), list):
                            changelog = [str(x) for x in vdata["changelog"]]
                    except Exception:
                        pass
                elif rel == "app/__init__.py" and not version:
                    try:
                        src = zf.read(info).decode("utf-8", errors="ignore")
                        m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', src)
                        if m:
                            version = m.group(1).strip()
                    except Exception:
                        pass

            # Must contain core app code to be recognized as an update archive
            if not any(f.startswith("app/") for f in valid_files):
                return None

            if not version:
                m_fname = re.search(r"v(\d+(?:\.\d+)*)", os.path.basename(zip_path), re.IGNORECASE)
                version = m_fname.group(1) if m_fname else "unknown"

            sha = file_sha256(zip_path)
            is_newer = parse_version_tuple(version) > parse_version_tuple(current_version)
            return UpdateCandidate(
                zip_path=os.path.abspath(zip_path),
                version=version,
                sha256=sha,
                mtime=os.path.getmtime(zip_path),
                changelog=changelog,
                file_count=len(valid_files),
                is_newer=is_newer,
            )
    except (zipfile.BadZipFile, OSError):
        return None


def scan_downloads_for_update(
    downloads_dir: str | None = None,
    current_version: str = APP_VERSION,
    only_newer: bool = True,
) -> UpdateCandidate | None:
    """Find the newest AI Novel Translator ZIP archive in Downloads.

    When only_newer=True (default), strictly requires archive version > current_version
    so an already-installed version sitting in Downloads will never trigger a false prompt.
    """
    folder = downloads_dir or get_downloads_dir()
    if not os.path.isdir(folder):
        return None

    last_sha = str(settings.get("last_applied_update_sha", ""))
    ignored_sha = str(settings.get("ignored_update_sha", ""))

    candidates: list[UpdateCandidate] = []
    try:
        for fname in os.listdir(folder):
            low = fname.lower()
            if not low.endswith(".zip"):
                continue
            if "novel" not in low and "translator" not in low:
                continue
            cand = inspect_update_zip(os.path.join(folder, fname), current_version=current_version)
            if cand is None:
                continue
            if cand.sha256 in (last_sha, ignored_sha):
                continue
            if only_newer and not cand.is_newer:
                continue
            candidates.append(cand)
    except OSError:
        return None

    if not candidates:
        return None

    candidates.sort(
        key=lambda c: (c.is_newer, parse_version_tuple(c.version), c.mtime),
        reverse=True,
    )
    return candidates[0]


def apply_update_zip(
    zip_path: str,
    target_dir: str = BASE_DIR,
) -> UpdateApplyResult:
    """Safely extract update archive into target_dir, preserving user projects & settings."""
    cand = inspect_update_zip(zip_path)
    if cand is None:
        raise ValueError("Выбранный файл не является корректным архивом обновления AI Novel Translator.")

    cpp_path = os.path.join(target_dir, "native", "glossary_filter.cpp")
    old_cpp_sha = file_sha256(cpp_path) if os.path.isfile(cpp_path) else ""

    # Backup current app/ directory before overwriting
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = os.path.join(target_dir, "_update_backup", f"backup_{ts}_v{APP_VERSION}")
    os.makedirs(backup_dir, exist_ok=True)
    cur_app_dir = os.path.join(target_dir, "app")
    if os.path.isdir(cur_app_dir):
        shutil.copytree(cur_app_dir, os.path.join(backup_dir, "app"), dirs_exist_ok=True)

    applied = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        prefix = _detect_archive_prefix(zf.namelist())
        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = info.filename.replace("\\", "/")
            if prefix and not norm.startswith(prefix):
                continue
            rel = norm[len(prefix) :] if prefix else norm
            if not rel or rel.startswith("/") or ".." in rel.split("/"):
                continue

            top = rel.split("/", 1)[0]
            if top in PROTECTED_TOP_LEVEL or top not in ALLOWED_TOP_LEVEL:
                continue

            dest = os.path.join(target_dir, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with zf.open(info, "r") as src_f, open(dest, "wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f)
            applied += 1

    new_cpp_sha = file_sha256(cpp_path) if os.path.isfile(cpp_path) else ""
    cpp_changed = bool(new_cpp_sha) and (new_cpp_sha != old_cpp_sha)

    settings.update(
        {
            "last_applied_update_sha": cand.sha256,
            "ignored_update_sha": "",
        }
    )

    return UpdateApplyResult(
        applied_files=applied,
        backup_dir=backup_dir,
        cpp_changed=cpp_changed,
        new_version=cand.version,
        sha256=cand.sha256,
    )


def trigger_cpp_rebuild(target_dir: str = BASE_DIR) -> bool:
    """Launch native build script after an update if C++ source changed."""
    if platform.system() == "Windows":
        bat = os.path.join(target_dir, "native", "build_windows.bat")
        if os.path.isfile(bat):
            subprocess.Popen(["cmd", "/c", bat], cwd=target_dir)
            return True
    else:
        sh = os.path.join(target_dir, "native", "build_linux.sh")
        if os.path.isfile(sh):
            subprocess.Popen(["bash", sh], cwd=target_dir)
            return True
    return False


def restart_application() -> None:
    """Spawn a fresh instance of the app (.exe or python main.py)."""
    if getattr(sys, "frozen", False):
        subprocess.Popen([sys.executable, *sys.argv[1:]], cwd=BASE_DIR)
    else:
        main_py = os.path.join(BASE_DIR, "main.py")
        subprocess.Popen([sys.executable, main_py], cwd=BASE_DIR)
