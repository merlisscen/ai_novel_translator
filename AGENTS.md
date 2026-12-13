# AGENTS.md

## What this is
- Windows-first Tkinter desktop app for translating novels to Russian, with clipboard workflow and an OpenAI-compatible streaming API.
- `main.py` is the source entrypoint; `launcher.py` is the PyInstaller stub. The real controller is `TranslatorApp` in `app/ui/main_window.py`; business logic is flat modules in `app/`.
- There is no root manifest, linter, typechecker, or formatter. `tests/test_suite.py` (unittest) is the verification gate; `.github/workflows/tests.yml` runs the same install -> build DLL -> test sequence on windows-latest.

## Commands
- Install: `pip install -r requirements.txt` (runtime deps are only `pyperclip` and `python-docx`; everything else is stdlib).
- Run app: `python main.py` (opens a blocking Tk GUI, so don't use it for automated checks).
- Build native filter: `native\build_windows.bat` on Windows (pass `--nopause` from scripts/CI) or `bash native/build_linux.sh` on Linux/macOS. Output goes to the repo root (`glossary_filter.dll` / `.so` / `.dylib`), where `NativeFilterBridge` loads it; the binaries are gitignored, so a fresh checkout needs this build before tests.
- Test everything: `python tests/test_suite.py` (runs unittest, then a non-asserting benchmark).
- Run one test: `python -m unittest tests.test_suite.TestClassName.test_name -v`.
- Build EXE: `build_exe.bat` (Windows; installs PyInstaller, builds the DLL if missing, regenerates the icon, and writes `AINovelTranslator.exe` to the repo root).

## Testing quirks
- The app falls back to pure Python when the C++ library is absent, but the full test suite does not: `test_cpp_version_loaded` and C++/Python parity tests require the compiled library. Build it before running tests; rebuild it after editing the C++ source.
- The suite always runs a 20k-character / 2k-term benchmark after unittest; timings are informational, not assertions.
- Tests write only to temp dirs and need no API key or external network; the streaming test uses a localhost mock SSE server. Its cancellation case can print a `ConnectionAbortedError` traceback from the mock server, but the test still reports OK.
- DOCX tests are conditional on `python-docx`, but the core suite still imports all `app/` modules, so install requirements first.

## Hot-update / frozen quirks
- The EXE is built from `launcher.py` with `--exclude-module app` and loads `app/` from disk. ZIP updates only replace top-level `app`, `native`, `tests`, `main.py`, `launcher.py`, `build_exe.bat`, `requirements.txt`, `README.md`, and `version.json` (see `ALLOWED_TOP_LEVEL` in `app/updater.py`). Add any new shipped top-level file there.
- `PROTECTED_TOP_LEVEL` must keep `projects/`, `settings.json`, `global_prompt_template.txt`, `_update_backup/`, and native libraries safe; tests assert user data survives updates.
- Update ZIPs are found only in the user's Downloads folder, only when the filename contains "novel" or "translator", only when the archive contains `app/`, and by default only when its version is newer. An optional single top-level wrapper folder is supported.
- Frozen runtime dependencies must be explicitly imported in `launcher.py` because PyInstaller only bundles those. More importantly, `app/` must stay loadable by the older v14 EXE: `test_v15_hot_update_v14_exe_import_compatibility` hard-codes the allowed import set, which omits even `pathlib`, `math`, and `collections`. Check that test before adding any `app/` import. Avoid new dependencies; if unavoidable, update `launcher.py`, `requirements.txt`, and that test together, and accept that old EXEs cannot hot-load the new app.
- Version lives in both `app/__init__.py` (`APP_VERSION`) and `version.json` (`version`); keep them in sync (and the README title), and put user-visible notes in `version.json` `changelog` because the update dialog displays them. The updater compares archive versions against `APP_VERSION`.
- `BASE_DIR` from `app/config.py` is the repo root in source and the EXE's folder when frozen; resolve user-data paths from it, never from the current working directory. The update dialog offers a native rebuild when an applied ZIP changed `native/glossary_filter.cpp`.

## Code invariants
- C++ and Python filter implementations must return identical match codes. When changing matching/indexing logic, update both `native/glossary_filter.cpp` and `app/filter_engine.py` (match constants and `STOP_WORDS` are mirrored), rebuild the native library, and run the parity tests.
- Project layout: `projects/<name>/` contains `project.json`, `glossary.json`, canonical `translations/Chapter_<n>_raw.txt` Markdown, derived `Chapter_<n>.docx`/`.txt`, `draft.json`, `story_memory.txt`, and `glossary_backups/`; `settings.json` sits at the repo root. Book exporters read `Chapter_<n>_raw.txt` (fallback `.txt`), not DOCX. Persist via the atomic helpers in `app/config.py`.
- Glossary entries are either a plain translation string or `{"t": translation, "g": gender_code, "n": note, "a": aliases}`. Use `parse_glossary_full`, `build_glossary_value`, and `flatten_glossary_for_prompt` instead of assuming the shape.
- The global prompt template (`global_prompt_template.txt`, default in `app/prompt_templates.py`) only seeds a project's `system_instruction.txt`; existing projects keep their local copy and do not pick up later template edits. `build_translation_prompt` injects the filtered glossary at `{GLOSSARY_PLACEHOLDER}`.
- UI labels, prompts, QA warnings, and errors are Russian; keep new user-facing strings Russian (tests assert Russian QA titles).
- Defaults for every setting key live in `DEFAULT_SETTINGS` in `app/config.py`; add new keys there rather than handling missing keys ad hoc.
- `settings.json` and `projects/` are gitignored user data; never commit or overwrite them.
