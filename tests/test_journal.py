"""Integration tests against disposable projects. Run with unittest discover."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BASE = Path(os.environ.get("SKILL_DIR", Path(__file__).resolve().parents[1]))
SCRIPT = BASE / "scripts/journal.py"
spec = importlib.util.spec_from_file_location("journal", SCRIPT)
journal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal)
TASK = dict(id="issue-1", title="修复缓存", status="completed",
            changes="保留有效的空值", verification="单测通过 3 项")
CASE = dict(TASK, problem="空列表命中后依然回源", evidence="预填空列表，读两次回源两次",
            decision="真假值判断混淆空列表和缺失键", lesson="分别测试缺失键和空结果")
NOW = datetime(2026, 8, 1, 23, 59, tzinfo=timezone(timedelta(hours=8)))


class JournalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.logs = self.root / "docs" / "journal"

    def cli(self, data=TASK, *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--project", str(self.root), *args],
                              input=json.dumps(data), capture_output=True, encoding="utf-8",
                              env=dict(os.environ, PYTHONIOENCODING="utf-8"))

    def test_case(self):
        for expected in ("written", "duplicate"):
            result = self.cli(CASE, "--case")
            self.assertTrue(result.stdout.startswith(expected), result.stderr)
        path, = self.logs.glob("*.md")
        content = path.read_text(encoding="utf-8")
        self.assertEqual(content.count("【案例】修复缓存"), 1)
        positions = [content.index(CASE[k]) for k in
                     ("problem", "evidence", "decision", "changes", "verification", "lesson")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("conflict", self.cli(CASE).stderr)

    def test_case_requires_context(self):
        for key in ("problem", "evidence", "decision", "lesson"):
            entry = CASE.copy()
            del entry[key]
            self.assertIn("case requires", self.cli(entry, "--case").stderr)
        self.assertFalse(self.logs.exists())

    def test_failed_case(self):
        entry = dict(CASE, status="failed", verification="仍然超时，根因待查")
        self.assertNotEqual(self.cli(entry, "--case").returncode, 0)
        result = self.cli(dict(entry, remaining="检查回源耗时"), "--case")
        self.assertEqual(result.returncode, 0, result.stderr)
        path, = self.logs.glob("*.md")
        self.assertIn("检查回源耗时", path.read_text(encoding="utf-8"))

    def test_legacy_rule(self):
        path = self.root / "AGENTS.md"
        original = journal.LEGACY_RULE.encode("utf-8")
        path.write_bytes(original)
        self.assertIn("already-enabled", self.cli(None, "--enable-project").stdout)
        self.assertEqual(path.read_bytes(), original)

    def test_retry_after_midnight(self):
        _, path = journal.record(self.root, TASK.copy(), NOW)
        before = path.read_bytes()
        self.assertIn("23:59 +0800", before.decode())
        result = journal.record(self.root, TASK.copy(), NOW + timedelta(minutes=1))
        self.assertEqual(result, ("duplicate", path))
        self.assertEqual(before, path.read_bytes())
        self.assertEqual(len(list(self.logs.iterdir())), 1)

    def test_conflict(self):
        _, path = journal.record(self.root, TASK.copy(), NOW)
        with self.assertRaisesRegex(ValueError, "conflict"):
            journal.record(self.root, dict(TASK, changes="另一项修改"), NOW)
        self.assertNotIn("另一项", path.read_text(encoding="utf-8"))

    def test_existing_file(self):
        self.logs.mkdir(parents=True)
        file = self.logs / "2026-08-01.md"
        file.write_bytes(b"custom\r\ncontent")
        journal.record(self.root, TASK.copy(), NOW)
        self.assertTrue(file.read_bytes().startswith(b"custom\r\ncontent\n\n"))

    def test_nonterminal(self):
        for status in ("waiting", "in_progress", "paused", "unknown"):
            self.assertNotEqual(self.cli(dict(TASK, status=status)).returncode, 0)
        self.assertFalse(self.logs.exists())

    def test_incomplete(self):
        for status in ("failed", "cancelled"):
            entry = dict(TASK, id=status, status=status)
            self.assertNotEqual(self.cli(entry).returncode, 0)
            res = self.cli(dict(entry, remaining="待重试"))
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_credentials_not_echoed(self):
        for secret in ("token=demo_dummy", "Bearer demo_dummy", "密码：demo_dummy",
                       "https://user:demo_dummy@example.invalid", "api_key: demo_dummy"):
            res = self.cli(dict(TASK, evidence=secret))
            self.assertNotEqual(res.returncode, 0)
            self.assertNotIn("demo_dummy", res.stdout + res.stderr)
        self.assertFalse(self.logs.exists())

    def test_bad_input(self):
        for obj in ({}, [], dict(TASK, id="../../attack"), dict(TASK, title="line\n###"),
                    dict(TASK, verification=""), dict(TASK, raw="extra")):
            self.assertNotEqual(self.cli(obj).returncode, 0)
        self.assertFalse(self.logs.exists())

    def test_enable(self):
        path = self.root / "AGENTS.md"
        path.write_bytes(b"old\r\ntext")
        for expected in ("enabled", "already-enabled"):
            res = self.cli(None, "--enable-project")
            self.assertIn(expected, res.stdout, res.stderr)
        self.assertTrue(path.read_bytes().startswith(b"old\r\ntext"))
        self.assertEqual(path.read_bytes().count(b"$task-journal"), 1)
        self.assertIn("可复用", path.read_text(encoding="utf-8"))
        self.assertFalse(self.logs.exists())

    def test_concurrent(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda i: self.cli(dict(TASK, id=f"item-{i%5}")), range(15)))
        for res in results:
            self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(sum(r.stdout.startswith("written") for r in results), 5)
        self.assertEqual(sum(r.stdout.startswith("duplicate") for r in results), 10)
        self.assertEqual(sum(p.read_bytes().count(b"<!-- task-journal ") for p in self.logs.glob("*.md")), 5)

    def test_linked_dir(self):
        with tempfile.TemporaryDirectory() as external:
            try:
                (self.root / "docs").symlink_to(external, target_is_directory=True)
            except OSError:
                self.skipTest("symlink not available")
            self.assertNotEqual(self.cli().returncode, 0)
            self.assertEqual(list(Path(external).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
