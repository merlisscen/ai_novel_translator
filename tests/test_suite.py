#!/usr/bin/env python3
"""Comprehensive test suite and benchmark for AI Novel Translator v15.0."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
import zipfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app.book_exporter import export_book_docx, export_book_epub, export_book_fb2, export_book_txt
from app.chapter_service import (
    build_translation_prompt,
    clear_draft,
    delete_chapter_files,
    get_latest_and_next_chapter,
    list_chapter_numbers,
    load_draft,
    load_queue_from_files,
    save_draft,
    save_translated_chapter,
    search_across_chapters,
    split_book_text_into_chapters,
    split_raw_chapter,
)
from app.docx_exporter import HAS_DOCX, save_markdown_as_docx
from app.filter_engine import (
    MATCH_CONDENSED,
    MATCH_EXACT,
    MATCH_FUZZY,
    MATCH_NONE,
    MATCH_PARTIAL,
    NativeFilterBridge,
    filter_glossary,
    find_highlight_spans,
    python_filter_keys,
)
from app.glossary_manager import (
    apply_glossary_changes,
    auto_fix_translation,
    backup_glossary,
    build_glossary_value,
    check_glossary_consistency,
    compute_glossary_diff,
    diagnose_glossary,
    export_glossary_csv,
    flatten_glossary_for_prompt,
    import_glossary_csv,
    list_glossary_backups,
    load_glossary,
    parse_ai_response,
    parse_glossary_entry,
    parse_glossary_full,
    save_glossary,
    validate_translation_qa,
)
from app.llm_client import LLMClientError, LLMConfig, stream_chat_completion
from app.prompt_templates import load_project_meta, render_instruction_template, save_project_meta
from app.updater import apply_update_zip, inspect_update_zip, scan_downloads_for_update


class TestFilterEngineParityAndAccuracy(unittest.TestCase):
    """Verify both C++ v2.0 native library and Python fallback on CJK, EN, RU edge cases."""

    def _run_both(self, raw_text: str, keys: list[str]) -> tuple[list[int], list[int]]:
        py_res = python_filter_keys(raw_text, keys)
        cpp_res = NativeFilterBridge.filter_keys(raw_text, keys)
        self.assertIsNotNone(cpp_res, "Expected compiled glossary_filter.so/.dll for test")
        assert cpp_res is not None
        self.assertEqual(
            cpp_res,
            py_res,
            f"C++ vs Python mismatch!\nKeys: {keys}\nC++:  {cpp_res}\nPy:   {py_res}",
        )
        return cpp_res, py_res

    def test_cpp_version_loaded(self) -> None:
        self.assertIsNotNone(NativeFilterBridge.load())
        self.assertIn("C++ v2.0", NativeFilterBridge.backend_label())

    def test_short_ascii_multi_occurrence_bug_fixed(self) -> None:
        raw = "The jinx was broken, and then Jin stepped forward into the light. Not injin."
        cpp_res, _ = self._run_both(raw, ["Jin", "jix", "inj"])
        self.assertEqual(cpp_res[0], MATCH_EXACT)
        self.assertEqual(cpp_res[1], MATCH_NONE)
        self.assertEqual(cpp_res[2], MATCH_NONE)

    def test_damerau_levenshtein_insertions_deletions_transpositions(self) -> None:
        raw = "Yesterday Dolorres met Arthru and SngJinwoo at the gate, while Doloress waved."
        keys = ["Dolores", "Arthur", "Sung Jinwoo", "CompletelyAbsent"]
        cpp_res, _ = self._run_both(raw, keys)
        self.assertEqual(cpp_res[0], MATCH_EXACT)
        self.assertEqual(cpp_res[1], MATCH_FUZZY)
        self.assertEqual(cpp_res[2], MATCH_FUZZY)
        self.assertEqual(cpp_res[3], MATCH_NONE)

        cpp_ins, _ = self._run_both("Yesterday Dolorres walked alone.", ["Dolores"])
        self.assertEqual(cpp_ins[0], MATCH_FUZZY)

    def test_cjk_korean_chinese_japanese_true_codepoint_fuzzy(self) -> None:
        raw = "성진우는 「성·진·우」와 함께 太上老军을 만났고, ソンジヌ도 나타났다. 김독짜가 웃었다."
        keys = ["성 진우", "太上老君", "ソン・ジヌ", "김독자", "전혀없는이름"]
        cpp_res, _ = self._run_both(raw, keys)
        self.assertEqual(cpp_res[0], MATCH_CONDENSED)
        self.assertEqual(cpp_res[1], MATCH_FUZZY)
        self.assertEqual(cpp_res[2], MATCH_CONDENSED)
        self.assertEqual(cpp_res[3], MATCH_FUZZY)
        self.assertEqual(cpp_res[4], MATCH_NONE)

    def test_partial_match_stop_words_and_word_boundaries(self) -> None:
        raw = "He was thinking about a dragon while Jinwoo waited quietly."
        keys = ["King Arthur", "Crimson Dragon", "Sung Jinwoo"]
        cpp_res, _ = self._run_both(raw, keys)
        self.assertEqual(cpp_res[0], MATCH_NONE)
        self.assertEqual(cpp_res[1], MATCH_NONE)
        self.assertEqual(cpp_res[2], MATCH_PARTIAL)

    def test_cyrillic_case_folding_and_fullwidth(self) -> None:
        raw = "Великий АРХИМАГ Ёжик открыл ＷＯＲＬＤ портал."
        keys = ["архимаг", "ёжик", "world", "несуществующий"]
        cpp_res, _ = self._run_both(raw, keys)
        self.assertEqual(cpp_res[0], MATCH_EXACT)
        self.assertEqual(cpp_res[1], MATCH_EXACT)
        self.assertEqual(cpp_res[2], MATCH_EXACT)
        self.assertEqual(cpp_res[3], MATCH_NONE)

    def test_highlight_spans(self) -> None:
        raw = "성진우 entered the gate with Jinwoo."
        glos = {"characters": {"성 진우": "Сон Джинву", "Sung Jinwoo": "Сон Джинву"}}
        res = filter_glossary(raw, glos)
        spans = find_highlight_spans(raw, res.matches)
        self.assertGreaterEqual(len(spans), 2)
        extracted = [raw[s:e] for s, e, _ in spans]
        self.assertIn("성진우", extracted)
        self.assertIn("Jinwoo", extracted)


class TestGlossaryQAAndParsing(unittest.TestCase):
    def test_glossary_notes_and_flattening(self) -> None:
        val = build_glossary_value("Сон Джинву", "m", "ГГ, говорит кратко")
        self.assertEqual(val, {"t": "Сон Джинву", "g": "m", "n": "ГГ, говорит кратко"})
        self.assertEqual(parse_glossary_entry(val), ("Сон Джинву", "m", "ГГ, говорит кратко"))

        flat = flatten_glossary_for_prompt({"characters": {"성진우": val}})
        self.assertEqual(
            flat["characters"]["성진우"],
            "Сон Джинву (Пол: Мужской; Прим.: ГГ, говорит кратко)",
        )

    def test_parse_ai_response_cleans_markdown_and_dirty_json(self) -> None:
        ai_out = """Глава 12. Пробуждение

— Ты готов? — спросил Сон Джинву.

*«Пора начинать.»*

***

**[UPDATED_GLOSSARY]**
```json
{
  "characters": {
    "성진우": "Сон Джинву [М]", // главный герой
    "차해인": "Чха Хэ Ин (Пол: Женский)",
  },
  "items_skills_stats": {
    "Shadow Exchange": "Обмен Тенями",
    ...
  },
}
```
"""
        parsed = parse_ai_response(ai_out)
        self.assertTrue(parsed.has_marker)
        self.assertIsNone(parsed.json_error)
        self.assertTrue(parsed.translation_text.endswith("*«Пора начинать.»*"))
        assert parsed.parsed_glossary is not None
        self.assertEqual(parsed.parsed_glossary["characters"]["성진우"], {"t": "Сон Джинву", "g": "m"})
        self.assertEqual(parsed.parsed_glossary["characters"]["차해인"], {"t": "Чха Хэ Ин", "g": "f"})

    def test_qa_validator_catches_leaks_and_cjk(self) -> None:
        bad_text = (
            "Вот перевод главы:\n\n"
            "Сон Джинву (Пол: Мужской) посмотрел на Чха Хэ Ин [Ж] и сказал 성진우.\n"
            "**Незакрытый жирный текст"
        )
        issues = validate_translation_qa(bad_text)
        titles = " | ".join(i.title for i in issues)
        self.assertIn("Вступительная фраза", titles)
        self.assertIn("Пол/Прим", titles)
        self.assertIn("тега пола", titles)
        self.assertIn("непереведённые иероглифы", titles)
        self.assertIn("Незакрытая жирная", titles)

        clean_text = (
            "Глава 1. Начало\n\n"
            "— Пойдём, — спокойно произнёс Сон Джинву, осматривая зал.\n\n"
            "Воздух был пропитан холодной магией подземелья."
        )
        self.assertEqual(validate_translation_qa(clean_text), [])

    def test_diff_preserves_user_notes_and_protects_existing(self) -> None:
        current = {
            "characters": {
                "성진우": {"t": "Сон Джинву", "n": "моя заметка"},
                "차해인": {"t": "Чха Хэ Ин", "g": "f"},
            },
            "locations_organizations": {"Hunters": "Гильдия Охотников"},
        }
        incoming = {
            "characters": {
                "성진우": {"t": "Сон Джинву", "g": "m"},
                "차해인": {"t": "Ча Хэин", "g": "f"},
                "유진호": {"t": "Ю Джинхо", "g": "m"},
            },
            "events_concepts_terms": {"Hunters": "Охотники"},
        }
        changes = compute_glossary_diff(current, incoming)
        by_key = {c.original: c for c in changes}
        self.assertTrue(by_key["성진우"].selected)
        self.assertFalse(by_key["차해인"].selected)
        self.assertTrue(by_key["유진호"].selected)
        self.assertFalse(by_key["Hunters"].selected)

        updated, applied = apply_glossary_changes(current, changes)
        self.assertEqual(applied, 2)
        # User note on 성진우 must be preserved when gender is added!
        self.assertEqual(updated["characters"]["성진우"], {"t": "Сон Джинву", "g": "m", "n": "моя заметка"})

    def test_csv_roundtrip_with_notes_and_backups(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            glos = {
                "characters": {
                    "Alice": {"t": "Алиса", "g": "f", "n": "маг огня"},
                    "Bob": "Боб",
                },
                "items_skills_stats": {"Bob": "Дубликат"},
            }
            save_glossary(tmp, glos)
            self.assertIsNotNone(backup_glossary(tmp, chapter_label="5"))
            self.assertEqual(len(list_glossary_backups(tmp)), 1)

            diag = diagnose_glossary(load_glossary(tmp))
            self.assertEqual(diag.with_notes_count, 1)
            self.assertEqual(len(diag.duplicate_keys), 1)

            csv_path = os.path.join(tmp, "out.csv")
            export_glossary_csv(glos, csv_path)
            reloaded = import_glossary_csv(csv_path)
            self.assertEqual(reloaded["characters"]["Alice"], {"t": "Алиса", "g": "f", "n": "маг огня"})


class TestChaptersBooksAndUpdater(unittest.TestCase):
    def test_story_memory_splitter_and_book_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            save_project_meta(tmp, {"name": "SoloDemo", "lang": "Корейский", "genres": ["LitRPG"]})
            with open(os.path.join(tmp, "story_memory.txt"), "w", encoding="utf-8") as f:
                f.write("Арка 1: Джинву только что пробудил Систему.")

            save_glossary(tmp, {"characters": {"성진우": {"t": "Сон Джинву", "g": "m"}}})
            save_translated_chapter(tmp, "1", "# Глава 1. Пробуждение\n\n— Начнём, — сказал **Джинву**.\n\n> **Сила:** +1")
            save_translated_chapter(tmp, "2", "Глава 2. Подземелье\n\n*Бум!* Дверь распахнулась.")

            built = build_translation_prompt(tmp, "성진우가 일어났다.", chapter_num=3, use_story_memory=True)
            self.assertIn("Арка 1: Джинву только что пробудил Систему.", built.full_prompt)

            # Chapter splitter
            p1, p2 = split_raw_chapter("Абзац 1.\n\nАбзац 2.\n\nАбзац 3.\n\nАбзац 4.")
            self.assertTrue(p1 and p2)

            # Book exports: TXT, FB2 (valid XML), DOCX
            txt_book = os.path.join(tmp, "book.txt")
            self.assertEqual(export_book_txt(tmp, txt_book, book_title="Solo Demo"), 2)

            fb2_book = os.path.join(tmp, "book.fb2")
            self.assertEqual(export_book_fb2(tmp, fb2_book, book_title="Solo Demo", author="Chugong"), 2)
            tree = ET.parse(fb2_book)
            self.assertTrue(tree.getroot().tag.endswith("FictionBook"))

            if HAS_DOCX:
                docx_book = os.path.join(tmp, "book.docx")
                self.assertEqual(export_book_docx(tmp, docx_book, book_title="Solo Demo"), 2)
                self.assertTrue(os.path.isfile(docx_book))

    def test_local_zip_updater_preserves_user_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_root = os.path.join(tmp, "install")
            dl_dir = os.path.join(tmp, "Downloads")
            os.makedirs(os.path.join(app_root, "app"), exist_ok=True)
            os.makedirs(os.path.join(app_root, "projects", "MyNovel"), exist_ok=True)
            os.makedirs(dl_dir, exist_ok=True)

            # Existing user data that MUST survive update
            with open(os.path.join(app_root, "app", "sample.py"), "w", encoding="utf-8") as f:
                f.write("OLD = True\n")
            with open(os.path.join(app_root, "settings.json"), "w", encoding="utf-8") as f:
                f.write('{"theme": "dark"}')
            with open(os.path.join(app_root, "projects", "MyNovel", "glossary.json"), "w", encoding="utf-8") as f:
                f.write('{"characters": {"Hero": "Герой"}}')

            # Same-version archive in Downloads must NOT trigger an update prompt
            same_zip = os.path.join(dl_dir, "ai_novel_translator_v14.1.zip")
            with zipfile.ZipFile(same_zip, "w") as zf:
                zf.writestr("ai_novel_translator/version.json", json.dumps({"version": "14.1"}))
                zf.writestr("ai_novel_translator/app/__init__.py", 'APP_VERSION = "14.1"\n')
            self.assertIsNone(scan_downloads_for_update(downloads_dir=dl_dir, current_version="14.1"))

            # Build fake v15.0 update ZIP in Downloads (even containing a sneaky settings.json!)
            zip_path = os.path.join(dl_dir, "ai_novel_translator_v15.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr(
                    "ai_novel_translator/version.json",
                    json.dumps({"version": "15.0", "changelog": ["New super feature"]}),
                )
                zf.writestr("ai_novel_translator/app/__init__.py", 'APP_VERSION = "15.0"\n')
                zf.writestr("ai_novel_translator/app/sample.py", "NEW = True\n")
                # Even if an archive accidentally has settings.json or projects/, updater must ignore them!
                zf.writestr("ai_novel_translator/settings.json", '{"theme": "OVERWRITTEN"}')
                zf.writestr("ai_novel_translator/projects/MyNovel/glossary.json", "{}")

            cand = scan_downloads_for_update(downloads_dir=dl_dir, current_version="14.0")
            self.assertIsNotNone(cand)
            assert cand is not None
            self.assertEqual(cand.version, "15.0")
            self.assertTrue(cand.is_newer)
            self.assertEqual(cand.changelog, ["New super feature"])

            res = apply_update_zip(zip_path, target_dir=app_root)
            self.assertEqual(res.new_version, "15.0")
            self.assertTrue(os.path.isdir(res.backup_dir))

            # Verify app/ updated
            with open(os.path.join(app_root, "app", "sample.py"), "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "NEW = True\n")
            # Verify user data untouched!
            with open(os.path.join(app_root, "settings.json"), "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"theme": "dark"}')
            with open(os.path.join(app_root, "projects", "MyNovel", "glossary.json"), "r", encoding="utf-8") as f:
                self.assertIn("Герой", f.read())

            # Re-scanning after updating to 15.0 should return None (neither 14.1 nor 15.0 is newer)
            self.assertIsNone(scan_downloads_for_update(downloads_dir=dl_dir, current_version="15.0"))

    def test_icon_generator(self) -> None:
        from native.make_icon import build_ico

        with tempfile.TemporaryDirectory() as tmp:
            ico = os.path.join(tmp, "test.ico")
            build_ico(ico)
            self.assertTrue(os.path.isfile(ico))
            self.assertGreater(os.path.getsize(ico), 500)

    def test_v15_aliases_filter_highlight_and_csv(self) -> None:
        glos = {
            "characters": {
                "Sung Jinwoo": build_glossary_value(
                    "Сон Джинву", "m", "ГГ", ["진우", "Hunter Sung", "Shadow Boy"]
                )
            }
        }
        raw = "Сегодня 진우 зашёл в гильдию один, а потом прозвучало имя Hunter Sung."

        # Both C++ and Python backends must match via alias!
        for force_py in (True, False):
            res = filter_glossary(raw, glos, force_python=force_py)
            self.assertEqual(res.matched_count, 1)
            self.assertIn("Sung Jinwoo", res.filtered_glossary.get("characters", {}))
            self.assertTrue(res.matches[0].matched_via in ("진우", "Hunter Sung"))
            spans = find_highlight_spans(raw, res.matches)
            self.assertGreaterEqual(len(spans), 2)

        # 6-column CSV export + re-import preserves aliases
        with tempfile.TemporaryDirectory() as tmp:
            save_glossary(tmp, glos)
            # Load twice to exercise mtime cache
            g1 = load_glossary(tmp)
            g2 = load_glossary(tmp)
            self.assertEqual(g1, g2)
            self.assertEqual(parse_glossary_full(g2["characters"]["Sung Jinwoo"])[3], ["진우", "Hunter Sung", "Shadow Boy"])

            csv_path = os.path.join(tmp, "glos_v15.csv")
            export_glossary_csv(g2, csv_path)
            imp = import_glossary_csv(csv_path)
            t, g, n, a = parse_glossary_full(imp["characters"]["Sung Jinwoo"])
            self.assertEqual((t, g, n), ("Сон Джинву", "m", "ГГ"))
            self.assertEqual(a, ["진우", "Hunter Sung", "Shadow Boy"])

    def test_v15_autofix_and_consistency_qa(self) -> None:
        messy = (
            "Вот перевод главы:\n\n"
            "Сон Джинву (Пол: Мужской; Прим.: ГГ) [М] вошёл в зал.\n"
            "- Привет, - сказал он.\n"
            "  - Ну здравствуй.\n"
            "Он открыл врата (Вар.: Системы).\n\n"
            "[UPDATED_GLOSSARY]\n```json\n{\"characters\": {}}\n```"
        )
        fixed, fixes = auto_fix_translation(messy)
        self.assertGreaterEqual(len(fixes), 3)
        self.assertNotIn("Вот перевод главы", fixed)
        self.assertNotIn("(Пол:", fixed)
        self.assertNotIn("[М]", fixed)
        self.assertNotIn("(Вар.:", fixed)
        self.assertIn("— Привет,", fixed)
        self.assertIn("— Ну здравствуй.", fixed)
        self.assertIn("[UPDATED_GLOSSARY]", fixed)

        # Consistency QA: declined Russian form "Алого Клыка" matches "Алый Клык",
        # while completely omitted "Башня Теней" raises a warning.
        used_glos = {
            "characters": {"Jinwoo": {"t": "Сон Джинву", "g": "m"}},
            "locations_organizations": {"Shadow Tower": "Башня Теней"},
            "items_skills_stats": {"Crimson Fang": "Алый Клык"},
        }
        trans_text = "Сон Джинву выхватил клинок Алого Клыка и шаг за шагом пошёл вперёд."
        cons_issues = check_glossary_consistency(trans_text, used_glos)
        snippets = " ".join(i.snippet for i in cons_issues)
        self.assertIn("Башня Теней", snippets)
        self.assertNotIn("Алый Клык", snippets)
        self.assertNotIn("Сон Джинву", snippets)

    def test_v15_epub_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            save_translated_chapter(tmp, "1", "# Глава 1\n\n> [Уровень повышен!]\n\n— Вперёд, *герой*!\n\n***\n\nКонец сцены.")
            save_translated_chapter(tmp, "2", "Глава 2: Тень\n\nНовый день настал.")

            epub_path = os.path.join(tmp, "novel.epub")
            count = export_book_epub(tmp, epub_path, book_title="Хроники Тени", author="Тестер")
            self.assertEqual(count, 2)
            self.assertTrue(os.path.isfile(epub_path))

            with zipfile.ZipFile(epub_path, "r") as zf:
                names = zf.namelist()
                self.assertEqual(names[0], "mimetype")
                self.assertEqual(zf.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
                self.assertIn("META-INF/container.xml", names)
                self.assertIn("OEBPS/content.opf", names)
                self.assertIn("OEBPS/nav.xhtml", names)
                self.assertIn("OEBPS/toc.ncx", names)
                self.assertIn("OEBPS/ch_0001.xhtml", names)
                self.assertIn("OEBPS/ch_0002.xhtml", names)
                chap1 = zf.read("OEBPS/ch_0001.xhtml").decode("utf-8")
                self.assertIn('<blockquote class="sysbox">', chap1)
                self.assertIn("<em>герой</em>", chap1)
                self.assertIn("Хроники Тени", zf.read("OEBPS/content.opf").decode("utf-8"))

    def test_v15_global_search_and_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            save_translated_chapter(tmp, "1", "Сон Джинву вошёл в Красные Врата.\nТишина.")
            save_translated_chapter(tmp, "2", "Внутри Красных Врат пахло пеплом.\nБой начался.")

            hits = search_across_chapters(tmp, "красн", case_sensitive=False)
            self.assertEqual(len(hits), 2)
            self.assertEqual([h.chapter_num for h in hits], [1, 2])

            rx_hits = search_across_chapters(tmp, r"Красн\w+ Врат\w*", use_regex=True)
            self.assertEqual(len(rx_hits), 2)

            # Draft save / load / clear
            save_draft(tmp, "RAW text here", "AI response here", "7")
            d = load_draft(tmp)
            self.assertIsNotNone(d)
            assert d is not None
            self.assertEqual(d["raw"], "RAW text here")
            self.assertEqual(d["chapter"], "7")
            clear_draft(tmp)
            self.assertIsNone(load_draft(tmp))

    def test_v15_batch_queue_natural_sort_and_book_split(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("ch10.txt", "ch2.txt", "ch1.txt"):
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                    f.write(f"Content of {name}")
            items = load_queue_from_files(
                [os.path.join(tmp, n) for n in ("ch10.txt", "ch2.txt", "ch1.txt")]
            )
            self.assertEqual([it.label for it in items], ["ch1.txt", "ch2.txt", "ch10.txt"])

        big_book = (
            "Глава 1. Начало\nТекст первой главы.\n\n"
            "Глава 2. Встреча\nТекст второй главы.\n\n"
            "Chapter 3: The Gate\nThird chapter text."
        )
        chunks = split_book_text_into_chapters(big_book)
        self.assertEqual(len(chunks), 3)
        self.assertIn("Глава 1", chunks[0].label)
        self.assertIn("Глава 2", chunks[1].label)
        self.assertIn("Chapter 3", chunks[2].label)

    def test_v15_sse_streaming_and_cancel(self) -> None:
        import http.server
        import threading

        class MockSSEHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                try:
                    for part in ("Привет, ", "мир ", "перевода!"):
                        payload = json.dumps({"choices": [{"delta": {"content": part}}]})
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        time.sleep(0.02)
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except BrokenPipeError:
                    pass

        server = http.server.HTTPServer(("127.0.0.1", 0), MockSSEHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            cfg = LLMConfig(base_url=f"http://127.0.0.1:{port}/v1", api_key="test", model="mock")
            got: list[str] = []
            resp = stream_chat_completion(cfg, "sys", "usr", on_chunk=got.append)
            self.assertFalse(resp.cancelled)
            self.assertEqual(resp.content, "Привет, мир перевода!")
            self.assertEqual(got, ["Привет, ", "мир ", "перевода!"])

            # Test cancellation
            cancel = threading.Event()
            cancel.set()
            resp_c = stream_chat_completion(cfg, "sys", "usr", cancel_event=cancel)
            self.assertTrue(resp_c.cancelled)
        finally:
            server.shutdown()
            server.server_close()

    def test_v15_hot_update_v14_exe_import_compatibility(self) -> None:
        """Guarantee app/ never imports stdlib modules absent from v14.0 AINovelTranslator.exe."""
        import ast

        v14_exe_allowed = {
            "__future__", "copy", "csv", "ctypes", "dataclasses", "datetime",
            "docx", "glob", "hashlib", "html", "importlib", "json", "os",
            "platform", "pyperclip", "re", "shutil", "subprocess", "sys",
            "tempfile", "threading", "time", "tkinter", "traceback", "typing",
            "urllib", "winreg", "zipfile",
        }
        app_root = os.path.join(ROOT_DIR, "app")
        bad: list[str] = []
        for dp, _, fns in os.walk(app_root):
            for fn in fns:
                if not fn.endswith(".py"):
                    continue
                p = os.path.join(dp, fn)
                tree = ast.parse(open(p, "r", encoding="utf-8").read(), p)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for a in node.names:
                            top = a.name.split(".")[0]
                            if top not in v14_exe_allowed:
                                bad.append(f"{os.path.relpath(p, ROOT_DIR)}: import {a.name}")
                    elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                        top = node.module.split(".")[0]
                        if top not in v14_exe_allowed:
                            bad.append(f"{os.path.relpath(p, ROOT_DIR)}: from {node.module}")
        self.assertEqual(bad, [], f"Forbidden imports missing in v14.0 EXE: {bad}")


def run_benchmark() -> None:
    print("\n=== Performance Benchmark (20,000-char chapter x 2,000 glossary terms) ===")
    base_paragraph = (
        "성진우는 던전 입구에서 잠시 멈춰 섰다. Doloress와 함께 마력을 확인하며 "
        "Shadow Monarch의 기운을 느꼈다. 太上老军의 비급이 빛났고 ソンジヌ는 검을 뽑았다. "
        "The guild hunters prepared for battle inside the crimson gate.\n"
    )
    raw_text = base_paragraph * 120

    glossary: dict[str, dict[str, str]] = {"characters": {}, "events_concepts_terms": {}}
    glossary["characters"]["성 진우"] = "Сон Джинву"
    glossary["characters"]["Dolores"] = "Долорес"
    glossary["characters"]["太上老君"] = "Тайшан Лаоцзюнь"
    glossary["characters"]["ソン・ジヌ"] = "Сон Дзину"
    glossary["events_concepts_terms"]["Shadow Monarch"] = "Повелитель Теней"
    for i in range(1995):
        glossary["events_concepts_terms"][f"TermKeyName_{i:04d}"] = f"Термин {i}"

    filter_glossary(raw_text, glossary, force_python=False)

    t0 = time.perf_counter()
    res_cpp = filter_glossary(raw_text, glossary, force_python=False)
    t_cpp = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    res_py = filter_glossary(raw_text, glossary, force_python=True)
    t_py = (time.perf_counter() - t0) * 1000.0

    print(f"  Text length : {len(raw_text):,} chars | Glossary: {res_cpp.total_terms:,} terms")
    print(f"  {res_cpp.backend:<12}: {t_cpp:7.2f} ms  (matched {res_cpp.matched_count})")
    print(f"  {'Python':<12}: {t_py:7.2f} ms  (matched {res_py.matched_count})")
    if t_cpp > 0:
        print(f"  Speedup     : {t_py / t_cpp:.1f}x faster in C++")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    run_benchmark()
    sys.exit(0 if result.wasSuccessful() else 1)
