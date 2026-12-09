import json
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


HELPER = Path(__file__).resolve().parents[1] / "seed/home/.local/bin/sandbox-notify-download"


class DownloadNoticeTests(unittest.TestCase):
    def test_newly_completed_file_is_offered_once(self):
        watch = runpy.run_path(str(HELPER))["watch_downloads"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            downloads = root / "Downloads"
            downloads.mkdir()
            (downloads / "old.pdf").write_bytes(b"existing")
            (downloads / "link.pdf").symlink_to(downloads / "old.pdf")
            partial = downloads / "Report 1.pdf.crdownload"
            finished = downloads / "Report 1.pdf"
            offered = []
            steps = iter([
                lambda: partial.write_bytes(b"partial"),
                lambda: partial.write_bytes(b"still partial"),
                lambda: partial.rename(finished),
                lambda: None,
                lambda: None,
            ])
            with patch.dict(watch.__globals__, {
                "time": SimpleNamespace(sleep=lambda seconds: next(steps)()),
                "send_offer": lambda state, packet: offered.append(json.loads(packet)["body"]),
            }):
                with self.assertRaises(StopIteration):
                    watch(root, root)
            self.assertEqual(offered, ["Downloads/Report%201.pdf"])

    def test_paths_outside_file_manager_are_rejected(self):
        packet = runpy.run_path(str(HELPER))["download_packet"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            root.mkdir()
            outside = root.parent / "private.pdf"
            outside.touch()
            with self.assertRaises(ValueError):
                packet(root, outside)
