#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unittest suite for video-prompt-compiler v1.12.0."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
REPO_ROOT = SKILL_ROOT.parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

import feedback_log  # noqa: E402
import route  # noqa: E402
import validate_prompt  # noqa: E402


class TestModelRoutingAndCards(unittest.TestCase):
    """1) 5 类模型及大小写/别名路由 + 新增形式与档位检查。"""

    def test_five_model_families_and_aliases(self):
        cases = [
            ("Wan3.0", "Wan3.0", "05", "wan"),
            ("wan3.0", "Wan3.0", "05", "wan"),
            ("WAN3.0-VIDEO", "Wan3.0", "05", "wan"),
            ("wan3.0-video-prime", "Wan3.0", "05", "wan"),
            ("happywan", "happywan", "05b", "happywan"),
            ("HappyWan", "happywan", "05b", "happywan"),
            ("happywan-prime", "happywan", "05b", "happywan"),
            ("Seedance-2.5", "Seedance-2.5", "05c", "seedance"),
            ("seedance-2.0", "Seedance-2.5", "05c", "seedance"),
            ("seedance-2.5-flash", "Seedance-2.5", "05c", "seedance"),
            ("SEEDANCE", "Seedance-2.5", "05c", "seedance"),
            ("MultiModal-Hua", "MultiModal-Hua", "05c", "hua_series"),
            ("hua 2.6flash", "MultiModal-Hua", "05c", "hua_series"),
            ("HUA 2.6FLASH", "MultiModal-Hua", "05c", "hua_series"),
            ("hua 2.5", "MultiModal-Hua", "05c", "hua_series"),
            ("hua2.5flash720p", "MultiModal-Hua", "05c", "hua_series"),
            ("hua2.5flash480p", "MultiModal-Hua", "05c", "hua_series"),
            ("720fast", "MultiModal-Hua", "05c", "hua_series"),
            ("2.0-720p", "MultiModal-Hua", "05c", "hua_series"),
            ("480fast", "MultiModal-Hua", "05c", "hua_series"),
            ("2.0-480p", "MultiModal-Hua", "05c", "hua_series"),
            ("multimodal-hua", "MultiModal-Hua", "05c", "hua_series"),
            ("hua-series", "MultiModal-Hua", "05c", "hua_series"),
            ("Kling", "Kling", "05c", "kling"),
            ("可灵", "Kling", "05c", "kling"),
            ("kling", "Kling", "05c", "kling"),
            ("kling-2.0", "Kling", "05c", "kling"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for raw_model, exp_canonical, exp_source, exp_checks in cases:
                with self.subTest(model=raw_model):
                    card = route.get_card("models", raw_model)
                    self.assertEqual(card["source"], exp_source)
                    self.assertEqual(card["checks"], exp_checks)

                    job_path = Path(tmp) / "job.json"
                    job_path.write_text(json.dumps({
                        "level": "L1",
                        "goal": "留资",
                        "form": "微剧情",
                        "quality": "精品定制",
                        "model": raw_model,
                    }, ensure_ascii=False), encoding="utf-8")
                    res = route.resolve(job_path)
                    self.assertEqual(res["模型标准名"], exp_canonical)
                    self.assertEqual(res["模型检查"], exp_checks)
                    self.assertTrue(
                        any(f.startswith(exp_source + "-") for f in res["按需读卡"]),
                        f"Expected {exp_source}-*.md in {res['按需读卡']}",
                    )

    def test_unknown_model_still_rejected(self):
        with self.assertRaises(ValueError):
            route.get_card("models", "unknown-model-999")

    def test_new_forms_and_levels_v23(self):
        forms = json.loads((SKILL_ROOT / "references/cards/forms.json").read_text(encoding="utf-8"))
        self.assertIn("单镜补拍", forms)
        self.assertTrue(forms["单镜补拍"]["singleShot"])
        self.assertEqual(forms["单镜补拍"]["minShot"], 1.5)
        self.assertIn("长口播装配", forms)
        self.assertEqual(forms["长口播装配"]["rate"], [5.5, 7.2])
        self.assertIn("角落圆窗图解", forms)
        self.assertEqual(forms["角落圆窗图解"]["minShot"], 2.0)

        levels = json.loads((SKILL_ROOT / "references/cards/levels.json").read_text(encoding="utf-8"))
        for lv in ("L0", "L2"):
            self.assertIn("v2.3", levels[lv]["have"])
            self.assertIn("角落圆窗", levels[lv]["have"])
            self.assertIn("长口播", levels[lv]["have"])


class TestSingleShotMode(unittest.TestCase):
    """2) 单镜补拍（四段式单镜 & --single-shot 纯文本单镜）校验与错误拦截。"""

    def test_four_section_single_shot_passes(self):
        prompt = """【总体描述】
图片1=安静的清晨咖啡馆吧台空镜。
【全局约束】
图片1保持自然窗光与温暖木质色调，无文字。
【逐镜头】
镜1（0-5秒）缓慢右移推进，蒸汽从手冲壶口轻轻升起，阳光斜照在木质吧台与陶瓷杯上。
【声音】
轻柔的水流与安静咖啡馆环境底噪，无人声。
"""
        with tempfile.TemporaryDirectory() as tmp:
            job_path = Path(tmp) / "single_job.json"
            job_path.write_text(json.dumps({
                "level": "L1",
                "goal": "留资",
                "form": "单镜补拍",
                "quality": "精品定制",
                "model": "Wan3.0",
            }, ensure_ascii=False), encoding="utf-8")
            task = route.resolve(job_path)
            self.assertTrue(task.get("单镜模式"))

            ok, errors, warnings, stats = validate_prompt.validate_prompt(
                prompt,
                duration=5.0,
                min_shot_dur=task["形式"]["minShot"],
                profile=task["形式"]["profile"],
                require_rate=task["形式"]["rate"] is not None,
                model_checks=task["模型检查"],
                single_shot=bool(task.get("单镜模式")),
                model_name=task["选择"][4],
            )
            self.assertTrue(ok, f"Unexpected errors: {errors}")
            self.assertEqual(stats["total_duration"], 5.0)
            self.assertFalse(any("时长边界提醒" in w for w in warnings))

    def test_plain_text_single_shot_cli_passes(self):
        prompt = "@image1 中的木质办公桌在清晨自然窗光下保持静置，镜头缓慢推进，桌面陶瓷杯冒出轻柔热气，画面干净写实。"
        with tempfile.TemporaryDirectory() as tmp:
            pfile = Path(tmp) / "shot.md"
            pfile.write_text(prompt, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_DIR / "validate_prompt.py"),
                 str(pfile), "--single-shot", "--duration", "5", "--model", "hua 2.6flash"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("纯文本单镜", proc.stdout)

    def test_plain_text_single_shot_catches_template_braces(self):
        prompt = "@image1 的人物站在窗边微笑，背景是 {{城市名称}} 的清晨街景，柔和自然光。"
        ok, errors, _, _ = validate_prompt.validate_prompt(
            prompt, duration=5.0, profile="visual", require_rate=False,
            model_checks="wan", single_shot=True,
        )
        self.assertFalse(ok)
        self.assertTrue(any("变量污染" in e for e in errors), errors)

    def test_plain_text_single_shot_catches_happywan_hairline_trace(self):
        prompt = "仅用单首帧 @image1，造型师持笔在顾客额头动态运笔画发际线，自然室内光。"
        ok, errors, _, _ = validate_prompt.validate_prompt(
            prompt, duration=5.0, profile="visual", require_rate=False,
            model_checks="happywan", single_shot=True, model_name="happywan",
        )
        self.assertFalse(ok)
        self.assertTrue(any("单首帧动态画发际线" in e for e in errors), errors)


class TestMultiModalHuaAndLimits(unittest.TestCase):
    """3) MultiModal-Hua @image1 / @audio1 / @video1 闭合校验、跳号/悬空报错与计费叠加提醒。"""

    def test_multimodal_closure_and_video_billing_warn(self):
        prompt = """【总体描述】
@image1=女顾问正面半身参考图；@audio1=女顾问原声干声；@video1=原片轻推运镜参考。
【全局约束】
保持 @image1 的人物面貌与服装一致，画面纯净无文字，参考 @video1 的柔和推进节奏。
【逐镜头】
镜1（0-5秒）镜头沿 @video1 的缓推轨迹靠近，@image1 的人物自然点头，使用 @audio1 清晰表达，台词：「这一步先看账本」。
【声音】
人声使用 @audio1 原声，背景保持安静室内底噪。
"""
        ok, errors, warnings, stats = validate_prompt.validate_prompt(
            prompt, duration=5.0, profile="visual", require_rate=False,
            model_checks="hua_series", single_shot=True, model_name="hua 2.6flash",
        )
        self.assertTrue(ok, f"Unexpected errors: {errors}")
        self.assertEqual(stats["declared_images"], ["图片1"])
        self.assertEqual(stats["declared_audios"], ["音频1"])
        self.assertEqual(stats["declared_videos"], ["视频1"])
        self.assertTrue(
            any("[参考视频计费提醒]" in w and "叠加进计费秒数" in w for w in warnings),
            warnings,
        )

    def test_multimodal_dangling_and_gap_errors(self):
        # @image2 跳号，@audio2 悬空未用，@video2 未声明先用
        prompt = """【总体描述】
@image1=人物正面；@image3=办公桌；@audio1=干声；@audio2=备用声；@video1=运镜参考。
【全局约束】
参考 @image1 与 @image3，结合 @video1 与 @video2 运镜。
【逐镜头】
镜1（0-5秒）@image1 在 @image3 前说话，使用 @audio1，延续 @video1 与 @video2 节奏。
【声音】
使用 @audio1 原声。
"""
        ok, errors, warnings, _ = validate_prompt.validate_prompt(
            prompt, duration=5.0, profile="visual", require_rate=False,
            model_checks="hua_series", single_shot=True, model_name="hua 2.6flash",
        )
        self.assertFalse(ok)
        self.assertTrue(any("参考图跳号" in e for e in errors), errors)
        self.assertTrue(any("参考音频悬空未用" in e for e in errors), errors)
        self.assertTrue(any("参考视频未声明先用" in e for e in errors), errors)
        self.assertTrue(any("参考视频计费提醒" in w for w in warnings), warnings)

    def test_prose_video_duration_does_not_false_trigger_video_ref(self):
        prompt = "本视频5秒，@image1 站在安静客厅里，自然窗光缓缓变化，无台词。"
        ok, errors, warnings, stats = validate_prompt.validate_prompt(
            prompt, duration=5.0, profile="visual", require_rate=False,
            model_checks="hua_series", single_shot=True, model_name="hua 2.6flash",
        )
        self.assertTrue(ok, errors)
        self.assertEqual(stats["declared_videos"], [])
        self.assertFalse(any("参考视频计费提醒" in w for w in warnings), warnings)

    def test_mixed_cn_en_multimodal_syntax_compatibility(self):
        prompt = """【总体描述】
图1=人物参考；@图片2=窗边办公桌；音频1=人声干声；@视频1=原片运镜。
【全局约束】
保持 @图片1 与 图片2 一致，参考 视频1 的节奏。
【逐镜头】
镜1（0-5秒）@image1 在 图2 前自然开口，采用 @音频1 的音色，沿 @video1 轨迹缓推。
【声音】
使用 音频1 原声，安静室内环境音。
"""
        ok, errors, warnings, stats = validate_prompt.validate_prompt(
            prompt, duration=5.0, profile="visual", require_rate=False,
            model_checks="hua_series", single_shot=True, model_name="hua 2.6flash",
        )
        self.assertTrue(ok, errors)
        self.assertEqual(stats["declared_images"], ["图片1", "图片2"])
        self.assertEqual(stats["declared_audios"], ["音频1"])
        self.assertEqual(stats["declared_videos"], ["视频1"])
        self.assertTrue(any("参考视频计费提醒" in w for w in warnings), warnings)

    def test_hua_series_prompt_length_limits(self):
        body_4500 = "@image1 镜头缓缓推进。" + ("柔和自然光映照桌面纹理。" * 400)
        self.assertGreater(len(body_4500), 4000)
        self.assertLess(len(body_4500), 15000)

        ok_fast, errs_fast, _, _ = validate_prompt.validate_prompt(
            body_4500, duration=5.0, profile="visual", require_rate=False,
            model_checks="hua_series", single_shot=True, model_name="720fast",
        )
        self.assertFalse(ok_fast)
        self.assertTrue(any("4000" in e for e in errs_fast), errs_fast)

        ok_26, errs_26, _, _ = validate_prompt.validate_prompt(
            body_4500, duration=5.0, profile="visual", require_rate=False,
            model_checks="hua_series", single_shot=True, model_name="hua 2.6flash",
        )
        self.assertTrue(ok_26, errs_26)

        body_16000 = "@image1 镜头缓缓推进。" + ("柔和自然光映照桌面纹理。" * 1500)
        ok_26_over, errs_26_over, _, _ = validate_prompt.validate_prompt(
            body_16000, duration=5.0, profile="visual", require_rate=False,
            model_checks="hua_series", single_shot=True, model_name="hua 2.6flash",
        )
        self.assertFalse(ok_26_over)
        self.assertTrue(any("15000" in e for e in errs_26_over), errs_26_over)


class TestHappyWanAndOtherModelChecks(unittest.TestCase):
    """4) HappyWan 负面视觉诱发、单首帧画发际线、序数词漏标点、-20dB 及 Seedance/Kling 预检。"""

    def test_happywan_extended_defenses(self):
        prompt = """【总体描述】
图片1=顾问与客户单首帧起始画面。
【全局约束】
图片1保留温暖室内光，吊带长裙不采用，不要出现检测仪，海报乱码不进入画面，顾问手持印章准备翻页。
【逐镜头】
镜1（0-5秒）仅用单首帧图片1，顾问持笔在额头运笔画发际线，台词：「第一先把资料备齐，第二看交接清单」。
【声音】
清晰人声，背景音乐压低到 -20dB。
"""
        ok, errors, _, _ = validate_prompt.validate_prompt(
            prompt, duration=5.0, profile="visual", require_rate=False,
            model_checks="happywan", single_shot=True, model_name="happywan",
        )
        self.assertFalse(ok)
        joined = "\n".join(errors)
        self.assertIn("负面服装概率诱发", joined)
        self.assertIn("负面视觉诱发", joined)
        self.assertIn("单首帧动态画发际线", joined)
        self.assertIn("序数词漏停顿标点", joined)
        self.assertIn("声音段自伤词", joined)
        self.assertIn("高危道具动作", joined)

    def test_seedance_duration_and_first_last_adaptive(self):
        prompt = """【总体描述】
图1=首帧画面；图2=尾帧画面，采用首尾帧模式生成。
【全局约束】
保持图1到图2光影连贯，自然真实。
【逐镜头】
镜1（0-3秒）镜头从图1缓慢过渡到图2。
【声音】
安静环境音。
"""
        ok, errors, warnings, _ = validate_prompt.validate_prompt(
            prompt, duration=3.0, profile="visual", require_rate=False,
            model_checks="seedance", single_shot=True, model_name="seedance-2.5-flash",
        )
        self.assertFalse(ok)
        self.assertTrue(any("Seedance时长超界" in e for e in errors), errors)
        self.assertTrue(any("adaptive" in w for w in warnings), warnings)

    def test_kling_precision_product_closeup_blocked(self):
        prompt = "@image1 展示产品特写，近景清晰呈现表壳背面的黄铜细字刻度。"
        ok, errors, _, _ = validate_prompt.validate_prompt(
            prompt, duration=5.0, profile="visual", require_rate=False,
            model_checks="kling", single_shot=True, model_name="可灵",
        )
        self.assertFalse(ok)
        self.assertTrue(any("可灵产品特写红线" in e for e in errors), errors)


class TestBuiltinExamplesAndOptionalReviewHook(unittest.TestCase):
    """5) 回归测试仓库自带示例任务单 + 可选 content-review 登记钩子。"""

    def test_regression_builtin_examples(self):
        leadgen_job = REPO_ROOT / "examples/01-talking-head-leadgen/job.json"
        creative_job = REPO_ROOT / "examples/02-creative-ad/job.json"

        res_lead = route.resolve(leadgen_job)
        self.assertEqual(res_lead["模型标准名"], "Wan3.0")
        self.assertEqual(res_lead["模型检查"], "wan")
        self.assertIn("05-模型适配-Wan3.0.md", res_lead["按需读卡"])

        res_ad = route.resolve(creative_job)
        self.assertEqual(res_ad["模型检查"], "happywan")
        self.assertIn("05b-模型适配-HappyWan.md", res_ad["按需读卡"])
        self.assertIn("13-审美判断与创意策划.md", res_ad["按需读卡"])
        self.assertIn("12-从参考到原创.md", res_ad["按需读卡"])

    def test_optional_feedback_context_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            task_dir = Path(tmp) / "sample-task"
            task_dir.mkdir()

            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("VIDEO_REVIEW_REGISTER", None)
                self.assertIsNone(route.feedback_context(task_dir))
                self.assertIsNone(feedback_log.feedback_context(task_dir))

            with mock.patch.dict(os.environ, {"VIDEO_REVIEW_REGISTER": "1"}, clear=False), \
                 mock.patch("shutil.which", return_value=None):
                self.assertIsNone(route.feedback_context(task_dir))
                self.assertIsNone(feedback_log.feedback_context(task_dir))

            fake_proc = mock.Mock(stdout=json.dumps({"ok": True, "dir": str(task_dir)}))
            with mock.patch.dict(os.environ, {"VIDEO_REVIEW_REGISTER": "1"}, clear=False), \
                 mock.patch("shutil.which", return_value="/usr/local/bin/content-review"), \
                 mock.patch("subprocess.run", return_value=fake_proc) as mocked_run:
                self.assertEqual(route.feedback_context(task_dir), {"ok": True, "dir": str(task_dir)})
                self.assertEqual(feedback_log.feedback_context(task_dir), {"ok": True, "dir": str(task_dir)})
                self.assertEqual(mocked_run.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
