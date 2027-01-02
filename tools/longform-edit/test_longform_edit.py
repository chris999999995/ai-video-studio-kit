"""Offline unit tests for tools/longform-edit (plan validation, receipt integrity, cache path, beat bed)."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import long_edit  # noqa: E402

HAS_NUMPY_SCIPY = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("scipy") is not None
)


class LongformEditTests(unittest.TestCase):
    def test_example_plan_is_valid(self):
        plan_path = TOOL_DIR / "examples" / "minimal_plan.json"
        data = json.loads(plan_path.read_text(encoding="utf-8"))
        w, h, fps = long_edit.validate_plan(data)
        self.assertEqual((w, h, fps), (720, 1280, 30))
        self.assertEqual(sum(s["frames"] for s in data["shots"]), 300)

    def test_validate_plan_rejects_traversal_and_bad_values(self):
        bad_plans = [
            {"shots": []},
            {"shots": [{"file": "../escape.mp4", "frames": 30}]},
            {"shots": [{"file": "clip.avi", "frames": 30}]},
            {"shots": [{"file": "clip.mp4", "frames": 0}]},
            {"shots": [{"file": "clip.mp4", "frames": 30, "zoom": 2.5}]},
            {"shots": [{"file": "clip.mp4", "frames": 30, "start": -0.1}]},
        ]
        for plan in bad_plans:
            with self.assertRaises(ValueError, msg=f"should reject {plan}"):
                long_edit.validate_plan(plan)

    def test_cache_dir_default_and_env_override(self):
        old = os.environ.pop("LONGFORM_CACHE_DIR", None)
        try:
            default_dir = long_edit.get_cache_dir()
            self.assertEqual(
                default_dir,
                Path.home() / ".cache" / "ai-video-studio-kit" / "long-cache",
            )
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["LONGFORM_CACHE_DIR"] = tmp
                self.assertEqual(long_edit.get_cache_dir(), Path(tmp).resolve())
        finally:
            if old is not None:
                os.environ["LONGFORM_CACHE_DIR"] = old
            else:
                os.environ.pop("LONGFORM_CACHE_DIR", None)

    def test_receipt_verify_passes_and_catches_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "shot_01.mp4"
            clip.write_bytes(b"fake-clip-bytes")
            wav = root / "plan.wav"
            wav.write_bytes(b"fake-wav-bytes")
            plan = root / "plan.json"
            plan.write_text(
                json.dumps({"shots": [{"file": "shot_01.mp4", "frames": 30}]}),
                encoding="utf-8",
            )
            out_dir = root / "out"
            out_dir.mkdir()
            preview = out_dir / "preview.mp4"
            preview.write_bytes(b"fake-preview-bytes")
            receipt = {
                "frames": 30,
                "video": long_edit.sha256_file(preview),
                "plan": long_edit.sha256_file(plan),
                "mix": long_edit.sha256_file(wav),
                "inputs": {"shot_01.mp4": long_edit.sha256_file(clip)},
            }
            (out_dir / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")

            loaded = long_edit.verify(plan, out_dir)
            self.assertEqual(loaded["frames"], 30)

            # Tamper with preview.mp4
            preview.write_bytes(b"tampered-preview")
            with self.assertRaises(ValueError):
                long_edit.verify(plan, out_dir)

            # Restore preview, tamper with source clip
            preview.write_bytes(b"fake-preview-bytes")
            clip.write_bytes(b"tampered-clip")
            with self.assertRaises(ValueError):
                long_edit.verify(plan, out_dir)

    @unittest.skipUnless(HAS_NUMPY_SCIPY, "numpy/scipy not installed in minimal CI")
    def test_arrange_bed_aligns_attack_and_ducks_voice(self):
        import numpy as np
        import arrange_bed

        rate = arrange_bed.R
        dur_s = 2
        n = rate * dur_s
        clean = np.zeros((n, 2), dtype=np.float32)
        voice = np.zeros((n, 2), dtype=np.float32)
        # Put speech energy in the second half (1.0s - 1.8s)
        t_voice = np.arange(int(0.8 * rate)) / rate
        voice[rate : rate + len(t_voice), :] = (0.3 * np.sin(2 * np.pi * 300 * t_voice))[:, None]

        # Build a 4-second BGM track with a sharp transient jump at t = 1.50s
        bgm = np.full((rate * 4, 2), 0.05, dtype=np.float32)
        bgm[int(1.50 * rate) : int(1.60 * rate), :] = 0.8

        # Anchor at 1.00s -> best offset should shift 1.50s transient onto 1.00s (offset ~ 0.50s)
        mixed, report = arrange_bed.arrange(
            clean,
            voice,
            {"bed": bgm},
            [("bed", 0.0, 2.0, 0.0, 0.1)],
            anchors=[1.0],
        )
        self.assertEqual(len(report), 1)
        self.assertGreater(report[0]["attack"], report[0]["baseline"])
        self.assertAlmostEqual(report[0]["offset"], 0.5, delta=0.05)

        # Quiet bed energy during speech (1.2-1.6s) should be noticeably lower than silent region (0.3-0.7s)
        silent_rms = float(np.sqrt(np.mean(mixed[int(0.3 * rate) : int(0.7 * rate)] ** 2)))
        ducked_rms = float(np.sqrt(np.mean(mixed[int(1.2 * rate) : int(1.6 * rate)] ** 2)))
        self.assertLess(ducked_rms, silent_rms * 0.75)


if __name__ == "__main__":
    unittest.main()
