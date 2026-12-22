"""Offline deployment tests using separate generation and checkout directories."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from generate_certitude import build_dataset, publish_dataset
from prepare_publication import prepare_publication
from static_publication import REPORTS, publish_json_reports


class PublicationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.checkout = Path(folder.name) / "frontend"
        self.target = self.checkout / "public" / "data"
        self.target.mkdir(parents=True)
        self.source = Path(folder.name) / "generated"
        reports = [(name, lambda: {"generatedAt": "2026-12-12T12:00:00Z"})
                   for name, method in REPORTS.items() if method]
        publish_json_reports(self.source, reports, managed=True)
        self.current = self.generate(self.source)

    def generate(self, root):
        return publish_dataset(*build_dataset([], {}), output_dir=root / "certitude").name

    def test_clean_runner_uses_frontend_previous_version_and_preserves_unmanaged_files(self):
        self.generate(self.target)
        previous = self.generate(self.target)
        (self.target / "frontend.json").write_text("keep")
        (self.source / "unknown.json").write_text("ignore")
        (self.target / "retired.json").write_text("old")
        with patch.dict(REPORTS, {"retired.json": None}):
            prepare_publication(self.source, self.checkout)
        self.assertEqual((self.target / "frontend.json").read_text(), "keep")
        self.assertFalse((self.target / "unknown.json").exists())
        self.assertFalse((self.target / "retired.json").exists())
        root = self.target / "certitude"
        self.assertEqual({p.name for p in (root / "versions").iterdir()}, {previous, self.current})
        self.assertEqual(json.loads((root / "manifest.json").read_text())["datasetVersion"], self.current)

    def test_invalid_report_leaves_target_unchanged(self):
        old = self.target / "overview.json"
        old.write_text("old")
        (self.source / "city-rankings.json").write_text('{"generatedAt":"2025-12-12T12:00:00Z"}')
        with self.assertRaises(ValueError):
            prepare_publication(self.source, self.checkout)
        self.assertEqual(old.read_text(), "old")
        (self.source / "city-rankings.json").unlink()
        with self.assertRaises(FileNotFoundError):
            prepare_publication(self.source, self.checkout)
        self.assertEqual(old.read_text(), "old")

    def test_missing_scope_aborts_before_report_copy(self):
        next((self.source / "certitude" / "versions").rglob("*.json")).unlink()
        with self.assertRaises(FileNotFoundError):
            prepare_publication(self.source, self.checkout)
        self.assertEqual(list(self.target.iterdir()), [])
