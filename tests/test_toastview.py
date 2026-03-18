"""
Tests for toastview.py

Run with:
    python3 -m pytest tests/
    # or
    python3 -m unittest discover tests/
"""

import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Resolve the parent directory so we can import the module directly.
sys.path.insert(0, str(Path(__file__).parent.parent))
import toastview as tv

FIXTURES = Path(__file__).parent / "fixtures"


# ── human_size ────────────────────────────────────────────────────────────────

class TestHumanSize(unittest.TestCase):
    def test_zero_bytes(self):
        self.assertEqual(tv.human_size(0), "0 B")

    def test_under_1k(self):
        self.assertEqual(tv.human_size(512), "512 B")
        self.assertEqual(tv.human_size(1023), "1023 B")

    def test_kilobytes(self):
        self.assertEqual(tv.human_size(1024), "1.0 K")
        self.assertEqual(tv.human_size(1536), "1.5 K")

    def test_megabytes(self):
        self.assertEqual(tv.human_size(1024 ** 2), "1.0 M")

    def test_gigabytes(self):
        self.assertEqual(tv.human_size(1024 ** 3), "1.0 G")

    def test_terabytes(self):
        self.assertEqual(tv.human_size(1024 ** 4), "1.0 T")


# ── fmt_perms ─────────────────────────────────────────────────────────────────

class TestFmtPerms(unittest.TestCase):
    def test_rwxrwxrwx(self):
        self.assertEqual(tv.fmt_perms(0o777), "rwxrwxrwx")

    def test_rw_r__r__(self):
        self.assertEqual(tv.fmt_perms(0o644), "rw-r--r--")

    def test_rwxr_xr_x(self):
        self.assertEqual(tv.fmt_perms(0o755), "rwxr-xr-x")

    def test_no_perms(self):
        self.assertEqual(tv.fmt_perms(0o000), "---------")

    def test_read_only_all(self):
        mode = stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH
        self.assertEqual(tv.fmt_perms(mode), "r--r--r--")

    def test_length_always_nine(self):
        for mode in [0o000, 0o644, 0o755, 0o777, 0o700, 0o400]:
            self.assertEqual(len(tv.fmt_perms(mode)), 9, f"mode {oct(mode)}")


# ── file_type ─────────────────────────────────────────────────────────────────

class TestFileType(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _touch(self, name: str, content: bytes = b"") -> Path:
        p = self.tmp / name
        p.write_bytes(content)
        return p

    def test_directory(self):
        d = self.tmp / "mydir"
        d.mkdir()
        self.assertEqual(tv.file_type(d), "dir")

    def test_symlink(self):
        target = self._touch("target.txt")
        link   = self.tmp / "link.txt"
        link.symlink_to(target)
        self.assertEqual(tv.file_type(link), "link")

    def test_image_extensions(self):
        for ext in ["jpg", "jpeg", "png", "gif", "svg", "webp", "bmp", "ico"]:
            p = self._touch(f"file.{ext}")
            self.assertEqual(tv.file_type(p), "image", f".{ext}")

    def test_video_extensions(self):
        for ext in ["mp4", "mkv", "mov", "avi", "webm"]:
            p = self._touch(f"file.{ext}")
            self.assertEqual(tv.file_type(p), "video", f".{ext}")

    def test_audio_extensions(self):
        for ext in ["mp3", "flac", "ogg", "wav", "aac", "opus"]:
            p = self._touch(f"file.{ext}")
            self.assertEqual(tv.file_type(p), "audio", f".{ext}")

    def test_code_extensions(self):
        for ext in ["py", "js", "ts", "rs", "go", "c", "cpp", "sh", "rb", "lua"]:
            p = self._touch(f"file.{ext}")
            self.assertEqual(tv.file_type(p), "code", f".{ext}")

    def test_data_extensions(self):
        for ext in ["json", "yaml", "yml", "csv", "toml", "ini", "env", "sql"]:
            p = self._touch(f"file.{ext}")
            self.assertEqual(tv.file_type(p), "data", f".{ext}")

    def test_text_extensions(self):
        for ext in ["txt", "md", "rst", "log"]:
            p = self._touch(f"file.{ext}")
            self.assertEqual(tv.file_type(p), "text", f".{ext}")

    def test_archive_extensions(self):
        for ext in ["zip", "tar", "gz", "bz2", "7z", "rar", "dmg"]:
            p = self._touch(f"file.{ext}")
            self.assertEqual(tv.file_type(p), "archive", f".{ext}")

    def test_executable_no_extension(self):
        p = self._touch("myscript", b"#!/bin/sh\necho hi\n")
        p.chmod(0o755)
        self.assertEqual(tv.file_type(p), "exec")

    def test_executable_beats_unknown_extension(self):
        # A .xyz file that is executable should still be "exec"
        p = self._touch("tool.xyz123", b"#!/bin/sh\n")
        p.chmod(0o755)
        self.assertEqual(tv.file_type(p), "exec")

    def test_known_extension_wins_over_exec_bit(self):
        # A .py file that happens to be executable is still "code"
        p = self._touch("script.py", b"#!/usr/bin/env python3\n")
        p.chmod(0o755)
        self.assertEqual(tv.file_type(p), "code")

    def test_unknown_extension(self):
        p = self._touch("file.xyz123nobody")
        self.assertEqual(tv.file_type(p), "default")

    def test_fixture_py(self):
        self.assertEqual(tv.file_type(FIXTURES / "sample.py"), "code")

    def test_fixture_json(self):
        self.assertEqual(tv.file_type(FIXTURES / "sample.json"), "data")

    def test_fixture_md(self):
        self.assertEqual(tv.file_type(FIXTURES / "sample.md"), "text")

    def test_fixture_sh(self):
        self.assertEqual(tv.file_type(FIXTURES / "sample.sh"), "code")

    def test_fixture_csv(self):
        self.assertEqual(tv.file_type(FIXTURES / "sample.csv"), "data")

    def test_fixture_subdir(self):
        self.assertEqual(tv.file_type(FIXTURES / "subdir"), "dir")


# ── list_dir ──────────────────────────────────────────────────────────────────

class TestListDir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "alpha.txt").touch()
        (self.tmp / "Beta.py").touch()
        (self.tmp / ".hidden").touch()
        (self.tmp / "zdir").mkdir()
        (self.tmp / "adir").mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_dirs_before_files(self):
        entries = tv.list_dir(self.tmp)
        dir_idx  = [i for i, e in enumerate(entries) if e.is_dir()]
        file_idx = [i for i, e in enumerate(entries) if not e.is_dir()]
        self.assertTrue(all(d < f for d in dir_idx for f in file_idx))

    def test_dirs_sorted_case_insensitive(self):
        entries = tv.list_dir(self.tmp)
        dirs = [e.name for e in entries if e.is_dir()]
        self.assertEqual(dirs, sorted(dirs, key=str.lower))

    def test_files_sorted_case_insensitive(self):
        entries = tv.list_dir(self.tmp)
        files = [e.name for e in entries if not e.is_dir()]
        self.assertEqual(files, sorted(files, key=str.lower))

    def test_hidden_excluded_by_default(self):
        names = [e.name for e in tv.list_dir(self.tmp, show_hidden=False)]
        self.assertNotIn(".hidden", names)

    def test_hidden_included_when_requested(self):
        names = [e.name for e in tv.list_dir(self.tmp, show_hidden=True)]
        self.assertIn(".hidden", names)

    def test_permission_error_returns_empty(self):
        locked = self.tmp / "noaccess"
        locked.mkdir()
        locked.chmod(0o000)
        try:
            result = tv.list_dir(locked)
            self.assertEqual(result, [])
        finally:
            locked.chmod(0o755)

    def test_fixture_subdir_contains_nested(self):
        entries = tv.list_dir(FIXTURES / "subdir")
        names = [e.name for e in entries]
        self.assertIn("nested.txt", names)


# ── calc_grid ─────────────────────────────────────────────────────────────────

class TestCalcGrid(unittest.TestCase):
    @staticmethod
    def _paths(names):
        return [Path(n) for n in names]

    def test_empty_entries(self):
        ncols, col_w = tv.calc_grid([], 80)
        self.assertEqual(ncols, 1)

    def test_single_col_for_very_long_name(self):
        entries = self._paths(["a" * 70 + ".txt"])
        ncols, _ = tv.calc_grid(entries, 80)
        self.assertEqual(ncols, 1)

    def test_multiple_cols_for_short_names(self):
        entries = self._paths([f"a{i}.txt" for i in range(20)])
        ncols, _ = tv.calc_grid(entries, 80)
        self.assertGreater(ncols, 1)

    def test_col_w_times_ncols_fits_pane(self):
        entries = self._paths([f"file{i}.py" for i in range(10)])
        ncols, col_w = tv.calc_grid(entries, 60)
        self.assertLessEqual(ncols * col_w, 60)

    def test_ncols_at_least_one(self):
        entries = self._paths(["x.txt"])
        ncols, _ = tv.calc_grid(entries, 10)
        self.assertGreaterEqual(ncols, 1)

    def test_col_w_at_least_one(self):
        entries = self._paths(["x.txt"])
        _, col_w = tv.calc_grid(entries, 10)
        self.assertGreaterEqual(col_w, 1)

    def test_forced_grid_cols(self):
        original = tv.GRID_COLS
        try:
            tv.GRID_COLS = 3
            entries = self._paths([f"file{i}.py" for i in range(10)])
            ncols, _ = tv.calc_grid(entries, 90)
            self.assertEqual(ncols, 3)
        finally:
            tv.GRID_COLS = original


# ── preview_text ──────────────────────────────────────────────────────────────

class TestPreviewText(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_reads_all_lines(self):
        p = self.tmp / "t.txt"
        p.write_text("line1\nline2\nline3\n")
        self.assertEqual(tv.preview_text(p, 10), ["line1", "line2", "line3"])

    def test_respects_nlines_limit(self):
        p = self.tmp / "t.txt"
        p.write_text("\n".join(f"line{i}" for i in range(20)))
        result = tv.preview_text(p, 5)
        self.assertEqual(len(result), 5)

    def test_tabs_expanded(self):
        p = self.tmp / "t.txt"
        p.write_text("\thello\n")
        result = tv.preview_text(p, 5)
        self.assertFalse(result[0].startswith("\t"))
        self.assertIn("hello", result[0])

    def test_trailing_newline_stripped(self):
        p = self.tmp / "t.txt"
        p.write_text("hello\n")
        self.assertEqual(tv.preview_text(p, 5), ["hello"])

    def test_nonexistent_returns_error_list(self):
        result = tv.preview_text(self.tmp / "nope.txt", 5)
        self.assertIsInstance(result, list)
        self.assertTrue(result[0].startswith("["))

    def test_binary_with_null_bytes_no_exception(self):
        p = self.tmp / "b.bin"
        p.write_bytes(b"\x00\x01\x02hello\xff\xfe")
        result = tv.preview_text(p, 5)
        self.assertIsInstance(result, list)

    def test_fixture_py(self):
        result = tv.preview_text(FIXTURES / "sample.py", 5)
        self.assertEqual(result[0], "#!/usr/bin/env python3")

    def test_fixture_json(self):
        result = tv.preview_text(FIXTURES / "sample.json", 3)
        self.assertIn("{", result[0])

    def test_fixture_csv(self):
        result = tv.preview_text(FIXTURES / "sample.csv", 5)
        self.assertIn("id", result[0])


# ── _strip_non_sgr ────────────────────────────────────────────────────────────

class TestStripNonSgr(unittest.TestCase):
    def test_strips_cursor_hide(self):
        self.assertEqual(tv._strip_non_sgr("\x1b[?25lhello"), "hello")

    def test_strips_cursor_show(self):
        self.assertEqual(tv._strip_non_sgr("\x1b[?25hhello"), "hello")

    def test_strips_cursor_home(self):
        self.assertEqual(tv._strip_non_sgr("\x1b[Hhello"), "hello")

    def test_strips_erase_display(self):
        self.assertEqual(tv._strip_non_sgr("\x1b[2Jhello"), "hello")

    def test_preserves_sgr_color(self):
        line = "\x1b[32mgreen\x1b[0m"
        self.assertEqual(tv._strip_non_sgr(line), line)

    def test_preserves_256_color_sgr(self):
        line = "\x1b[38;5;208morange\x1b[0m"
        self.assertEqual(tv._strip_non_sgr(line), line)

    def test_plain_text_unchanged(self):
        self.assertEqual(tv._strip_non_sgr("hello world"), "hello world")

    def test_strips_non_sgr_keeps_sgr_mixed(self):
        line = "\x1b[?25l\x1b[32mgreen\x1b[0m\x1b[H"
        result = tv._strip_non_sgr(line)
        self.assertEqual(result, "\x1b[32mgreen\x1b[0m")

    def test_empty_string(self):
        self.assertEqual(tv._strip_non_sgr(""), "")

    def test_chafa_style_prefix(self):
        # Simulate what chafa emits before image content
        line = "\x1b[?25l\x1b[38;5;196m██\x1b[0m"
        result = tv._strip_non_sgr(line)
        self.assertNotIn("\x1b[?25l", result)
        self.assertIn("\x1b[38;5;196m", result)


# ── _sanitize_line ────────────────────────────────────────────────────────────

class TestSanitizeLine(unittest.TestCase):
    def test_removes_null_bytes(self):
        result = tv._sanitize_line("hello\x00world")
        self.assertNotIn("\x00", result)
        self.assertIn("hello", result)
        self.assertIn("world", result)

    def test_multiple_nulls(self):
        result = tv._sanitize_line("\x00\x00hello\x00")
        self.assertNotIn("\x00", result)

    def test_only_nulls(self):
        result = tv._sanitize_line("\x00\x00\x00")
        self.assertEqual(result, "")

    def test_plain_text_unchanged(self):
        self.assertEqual(tv._sanitize_line("hello world"), "hello world")

    def test_empty_string(self):
        self.assertEqual(tv._sanitize_line(""), "")

    def test_fixture_binary_survives(self):
        """Reading the binary fixture via preview_text then sanitizing must not crash."""
        lines = tv.preview_text(FIXTURES / "sample.bin", 10)
        for line in lines:
            sanitized = tv._sanitize_line(line)
            self.assertNotIn("\x00", sanitized)


# ── get_meta ──────────────────────────────────────────────────────────────────

class TestGetMeta(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_returns_expected_keys(self):
        p = self.tmp / "file.txt"
        p.write_text("hello")
        meta = tv.get_meta(p)
        for key in ("size", "perms", "owner", "group", "mtime", "links", "inode"):
            self.assertIn(key, meta, f"missing key: {key}")

    def test_size_format(self):
        p = self.tmp / "file.txt"
        p.write_bytes(b"x" * 512)
        meta = tv.get_meta(p)
        self.assertEqual(meta["size"], "512 B")

    def test_perms_length(self):
        p = self.tmp / "file.txt"
        p.write_text("x")
        meta = tv.get_meta(p)
        self.assertEqual(len(meta["perms"]), 9)

    def test_mtime_format(self):
        p = self.tmp / "file.txt"
        p.write_text("x")
        meta = tv.get_meta(p)
        # Should be YYYY-MM-DD HH:MM
        import re
        self.assertRegex(meta["mtime"], r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")

    def test_nonexistent_returns_empty(self):
        meta = tv.get_meta(self.tmp / "nope.txt")
        self.assertEqual(meta, {})

    def test_fixture_md_has_nonzero_size(self):
        meta = tv.get_meta(FIXTURES / "sample.md")
        self.assertGreater(int(meta["size"].split()[0]), 0)


# ── preview_dir ───────────────────────────────────────────────────────────────

class TestPreviewDir(unittest.TestCase):
    def test_empty_directory(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            result = tv.preview_dir(tmp, 10)
            self.assertEqual(result, ["(empty)"])
        finally:
            shutil.rmtree(tmp)

    def test_lists_entries(self):
        result = tv.preview_dir(FIXTURES, 20)
        names_in_preview = " ".join(result)
        self.assertIn("sample.py", names_in_preview)
        self.assertIn("sample.json", names_in_preview)

    def test_respects_nlines(self):
        result = tv.preview_dir(FIXTURES, 2)
        self.assertLessEqual(len(result), 2)

    def test_dirs_have_trailing_slash(self):
        result = tv.preview_dir(FIXTURES, 20)
        subdir_lines = [l for l in result if "subdir" in l]
        self.assertTrue(any("subdir/" in l for l in subdir_lines))


# ── preview_image ─────────────────────────────────────────────────────────────

class TestPreviewImage(unittest.TestCase):
    TOAST_PNG = FIXTURES / "toast.png"

    def setUp(self):
        self.chafa_available = shutil.which("chafa") is not None

    def test_returns_list(self):
        if not self.chafa_available:
            self.skipTest("chafa not installed")
        result = tv.preview_image(self.TOAST_PNG, 20, 10)
        self.assertIsInstance(result, list)

    def test_returns_nonempty_output(self):
        if not self.chafa_available:
            self.skipTest("chafa not installed")
        result = tv.preview_image(self.TOAST_PNG, 20, 10)
        self.assertGreater(len(result), 0)

    def test_no_control_sequences_leaked(self):
        """Non-SGR escape sequences (cursor hide, erase, etc.) must not appear."""
        if not self.chafa_available:
            self.skipTest("chafa not installed")
        result = tv.preview_image(self.TOAST_PNG, 20, 10)
        full = "\n".join(result)
        # cursor-hide / cursor-show / erase sequences should be stripped
        self.assertNotIn("\x1b[?25", full)
        self.assertNotIn("\x1b[2J", full)

    def test_no_null_bytes(self):
        if not self.chafa_available:
            self.skipTest("chafa not installed")
        result = tv.preview_image(self.TOAST_PNG, 20, 10)
        for line in result:
            self.assertNotIn("\x00", line)

    def test_no_blank_first_line(self):
        if not self.chafa_available:
            self.skipTest("chafa not installed")
        result = tv.preview_image(self.TOAST_PNG, 20, 10)
        if result:
            self.assertGreater(tv._visible_len(result[0]), 0,
                               "First line of image preview must not be blank")

    def test_missing_file_does_not_crash(self):
        if not self.chafa_available:
            self.skipTest("chafa not installed")
        result = tv.preview_image(FIXTURES / "nonexistent.png", 20, 10)
        self.assertIsInstance(result, list)

    def test_chafa_not_found_returns_error(self):
        """When chafa binary is missing, preview_image returns an error message list."""
        original_cfg = tv._cfg
        try:
            tv._cfg = lambda key, default=None: "__no_such_binary__" if key == "chafa.path" else original_cfg(key, default)
            result = tv.preview_image(self.TOAST_PNG, 20, 10)
        finally:
            tv._cfg = original_cfg
        self.assertIsInstance(result, list)
        self.assertGreater(len(result), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
