import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Kit(unittest.TestCase):
    def test_remote_requires_opt_in(self):
        with tempfile.TemporaryDirectory() as folder:
            guard = Path(folder) / "rsync"
            guard.write_text("#!/bin/sh\nexit 91\n")
            guard.chmod(0o700)
            for command in ("doctor", "sync"):
                result = subprocess.run(["bash", "tools/capability-engine/bin/ce", command],
                    env={"HOME": folder, "PATH": folder + ":" + os.environ["PATH"]},
                    capture_output=True)
                self.assertEqual(result.returncode, 2, result.stderr)

    def test_examples(self):
        base = Path("skills/video-prompt-compiler")
        for example in ("01-talking-head-leadgen", "02-creative-ad"):
            job = Path("examples") / example / "job.json"
            output = subprocess.check_output([sys.executable, base / "scripts/route.py", job])
            route = json.loads(output)
            self.assertIn(json.loads(job.read_text())["form"], route["选择"])
            cards = route["按需读卡"]
            self.assertTrue(cards)
            for card in cards:
                self.assertTrue((base / "references" / card).is_file(), card)
            if example.startswith("02"):
                self.assertTrue({"12", "13"} <= {name[:2] for name in cards})

    def test_portrait_feedback_project_scoped(self):
        base = Path("skills/video-prompt-compiler/scripts")
        with tempfile.TemporaryDirectory() as folder:
            proj = Path(folder)
            subprocess.run(
                [
                    sys.executable,
                    str(base / "portrait_feedback.py"),
                    str(proj),
                    "apply",
                    "natural_pace",
                    "--model",
                    "*",
                    "--revision",
                    "*",
                    "--evidence",
                    "sample-check",
                ],
                check=True,
                capture_output=True,
            )
            ledger = proj / "portrait-feedback.jsonl"
            self.assertTrue(ledger.is_file())
            self.assertIn("natural_pace", ledger.read_text(encoding="utf-8"))

    def test_longform_edit_cli_and_edit_integrity_present(self):
        self.assertTrue(Path("tools/cn_douyin_kit/edit_integrity.py").is_file())
        self.assertTrue(Path("tools/longform-edit/arrange_bed.py").is_file())
        res = subprocess.run(
            [sys.executable, "tools/longform-edit/long_edit.py", "--help"],
            capture_output=True,
            text=True,
            check=True,
        )
        for sub in ("assemble", "verify", "mix"):
            self.assertIn(sub, res.stdout)

    def test_review_notes_stay_out_of_reference_cards(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "skills/video-prompt-compiler/scripts/record_feedback.py"
            script.parent.mkdir(parents=True)
            shutil.copy("skills/video-prompt-compiler/scripts/record_feedback.py", script)
            subprocess.run([sys.executable, script, "record", "--category", "demo",
                            "--status", "fixed_and_passed", "--issue", "jump cut",
                            "--fix", "hold shot", "--sync-dict"], check=True, capture_output=True)
            local = Path(folder) / "my-feedback"
            self.assertIn("jump cut", (local / "review.jsonl").read_text())
            self.assertIn("hold shot", (local / "fixes.md").read_text())
            self.assertFalse((script.parent.parent / "references").exists())

    def test_feedback_stays_local(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "feedback/bundle_feedback.py"
            script.parent.mkdir()
            shutil.copy("feedback/bundle_feedback.py", script)

            def run(*args):
                return json.loads(subprocess.check_output([sys.executable, script, *args]))

            paths = set()
            for _ in range(2):
                run("log", "--summary", "字幕偏移 user@example.org 13800000000",
                    "--model", "https://example.org", "--fix", "password=sample-only")
                data = run("bundle")
                self.assertEqual(set(data), {"bundle_file", "count", "review_required"})
                self.assertTrue(data["review_required"])
                path = Path(data["bundle_file"])
                paths.add(path)
                text = path.read_text()
                self.assertIn("字幕偏移", text)
                for value in ("example.org", "13800000000", "sample-only"):
                    self.assertNotIn(value, text)
                self.assertEqual(run("status")["pending"], 0)
            self.assertEqual(len(paths), 2)
