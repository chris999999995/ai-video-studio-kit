#!/usr/bin/env python3
"""Pure-local creative multi-shot assembler, receipt verifier, and beat-aligned bed mixer.

No remote host or external API calls. Only decoded, frame-verified shots are
committed to the local cache.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CN_DOUYIN_KIT = HERE.parent / "cn_douyin_kit"
for _p in (HERE, CN_DOUYIN_KIT):
    _s = str(_p)
    if _p.is_dir() and _s not in sys.path:
        sys.path.insert(0, _s)

CACHE_TTL_SECONDS = 7 * 86400
VALID_VIDEO_EXTS = (".mp4", ".mov")


def check(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def get_cache_dir() -> Path:
    override = os.environ.get("LONGFORM_CACHE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".cache" / "ai-video-studio-kit" / "long-cache"


def find_ffmpeg() -> str:
    env_bin = os.environ.get("FFMPEG_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    env_dir = os.environ.get("FFMPEG_DIR", "").strip()
    if env_dir and (Path(env_dir) / "ffmpeg").is_file():
        return str(Path(env_dir) / "ffmpeg")
    for cand in (
        "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
        shutil.which("ffmpeg"),
    ):
        if cand and Path(cand).is_file():
            return str(cand)
    raise FileNotFoundError(
        "未找到 ffmpeg。请先安装 ffmpeg（macOS 推荐 brew install ffmpeg-full）或设置 FFMPEG_BIN。"
    )


def find_ffprobe(ffmpeg_bin: str) -> str | None:
    sibling = Path(ffmpeg_bin).with_name("ffprobe")
    if sibling.is_file():
        return str(sibling)
    found = shutil.which("ffprobe")
    return str(found) if found else None


def probe_streams(media_path: Path, ffmpeg_bin: str | None = None) -> list[dict]:
    ffprobe_bin = find_ffprobe(ffmpeg_bin) if ffmpeg_bin else shutil.which("ffprobe")
    if ffprobe_bin:
        out = sp.check_output(
            [ffprobe_bin, "-v", "error", "-show_streams", "-of", "json", str(media_path)]
        )
        return json.loads(out)["streams"]
    try:
        import av  # type: ignore
    except ImportError as exc:
        raise FileNotFoundError("未找到 ffprobe，且未安装可选依赖 PyAV (av)。") from exc
    with av.open(str(media_path)) as container:
        return [
            dict(
                duration=float(s.duration * s.time_base) if s.duration else container.duration / 1e6,
                nb_frames=s.frames,
                width=getattr(s, "width", 0),
                height=getattr(s, "height", 0),
            )
            for s in container.streams
        ]


def resolve_audio_path(plan_path: Path, plan_data: dict) -> Path:
    audio_name = plan_data.get("audio")
    if audio_name:
        check(
            isinstance(audio_name, str)
            and Path(audio_name).name == audio_name
            and audio_name.lower().endswith(".wav"),
            f"invalid audio name: {audio_name}",
        )
        return (plan_path.parent / audio_name).resolve()
    return plan_path.with_suffix(".wav").resolve()


def validate_plan(plan_data: dict) -> tuple[int, int, int]:
    check(isinstance(plan_data, dict), "plan 必须是 JSON 对象")
    shots = plan_data.get("shots")
    check(isinstance(shots, list) and len(shots) > 0, "plan 必须包含非空 shots 数组")

    width = plan_data.get("width", 720)
    height = plan_data.get("height", 1280)
    fps = plan_data.get("fps", 30)
    check(type(width) is int and width > 0 and width % 2 == 0, "width 须为正偶数")
    check(type(height) is int and height > 0 and height % 2 == 0, "height 须为正偶数")
    check(type(fps) is int and 1 <= fps <= 120, "fps 须为 1–120 整数")

    for i, shot in enumerate(shots):
        check(isinstance(shot, dict), f"shot[{i}] 须为对象")
        fname = shot.get("file")
        check(
            isinstance(fname, str)
            and Path(fname).name == fname
            and fname.lower().endswith(VALID_VIDEO_EXTS),
            f"invalid shot file: {fname}",
        )
        n = shot.get("frames")
        start = shot.get("start", 0)
        zoom = shot.get("zoom", 1)
        check(type(n) is int and n > 0, f"invalid frames in shot[{i}]")
        check(
            isinstance(start, (int, float)) and not isinstance(start, bool) and start >= 0,
            f"invalid start in shot[{i}]",
        )
        check(
            isinstance(zoom, (int, float)) and not isinstance(zoom, bool) and 1 <= zoom <= 2,
            f"invalid zoom in shot[{i}]",
        )
    return width, height, fps


def _run_ffmpeg(ffmpeg_bin: str, *args: object) -> None:
    sp.run([ffmpeg_bin, "-nostdin", "-v", "error", "-xerror", *map(str, args)], check=True)


def _prune_cache(cache_dir: Path) -> None:
    now = time.time()
    for mp4 in cache_dir.glob("*.mp4"):
        try:
            if now - mp4.stat().st_mtime > CACHE_TTL_SECONDS:
                mp4.unlink(missing_ok=True)
                mp4.with_suffix(".sha").unlink(missing_ok=True)
        except OSError:
            pass


def verify(plan_path: Path, out_dir: Path) -> dict:
    """Verify preview.mp4, plan.json, mix audio, and all input clips against receipt.json."""
    plan_path = plan_path.resolve()
    out_dir = out_dir.resolve()
    receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
    plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
    audio_path = resolve_audio_path(plan_path, plan_data)

    for key, path in (
        ("video", out_dir / "preview.mp4"),
        ("plan", plan_path),
        ("mix", audio_path),
    ):
        if not path.is_file() or sha256_file(path) != receipt.get(key):
            raise ValueError(f"receipt mismatch: {key}")

    inputs = receipt.get("inputs")
    if not isinstance(inputs, dict) or not inputs:
        raise ValueError("receipt mismatch: inputs")
    for fname, expected_sha in inputs.items():
        if Path(fname).name != fname:
            raise ValueError(f"invalid input name in receipt: {fname}")
        src = plan_path.parent / fname
        if not src.is_file() or sha256_file(src) != expected_sha:
            raise ValueError(f"source changed: {fname}")
    return receipt


def assemble(plan_path: Path, out_dir: Path, *, skip_integrity: bool = False) -> dict:
    """Assemble a frame-accurate local preview with cached shots, receipt, and edit integrity check."""
    plan_path = plan_path.resolve()
    out_dir = out_dir.expanduser().resolve()
    if out_dir.exists() or out_dir.is_symlink():
        raise FileExistsError(f"输出目录已存在，请指定新目录：{out_dir}")
    out_dir.parent.mkdir(parents=True, exist_ok=True)

    plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
    width, height, fps = validate_plan(plan_data)
    audio_path = resolve_audio_path(plan_path, plan_data)
    if not audio_path.is_file():
        raise FileNotFoundError(f"缺少配乐/混音音频文件：{audio_path}")

    ffmpeg_bin = find_ffmpeg()
    cache_dir = get_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    _prune_cache(cache_dir)

    script_version = sha256_file(Path(__file__))
    audio_tol = float(plan_data.get("audio_tolerance_s", 0.01))

    with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix=".longform-") as tmp:
        stage = Path(tmp)
        dest = stage / "out"
        dest.mkdir()

        keys: dict[str, str] = {}
        rebuilt: list[int] = []
        total_frames = 0
        concat_lines: list[str] = []

        for idx, shot in enumerate(plan_data["shots"]):
            fname = shot["file"]
            src = (plan_path.parent / fname).resolve(strict=True)
            n_frames = shot["frames"]
            start = shot.get("start", 0)
            zoom = shot.get("zoom", 1)

            if fname not in keys:
                keys[fname] = sha256_file(src)
            cache_key = hashlib.sha256(
                json.dumps(
                    [script_version, keys[fname], n_frames, start, zoom, width, height, fps]
                ).encode("utf-8")
            ).hexdigest()
            cached_mp4 = cache_dir / f"{cache_key}.mp4"
            cached_sha = cached_mp4.with_suffix(".sha")

            if not (
                cached_mp4.is_file()
                and cached_sha.is_file()
                and sha256_file(cached_mp4) == cached_sha.read_text(encoding="utf-8").strip()
            ):
                temp_shot = stage / f"render_{idx}.mp4"
                scaled_w = round((width / 2) * zoom) * 2
                scaled_h = round((height / 2) * zoom) * 2
                vf = (
                    f"fps={fps},scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},setsar=1,format=yuv420p"
                )
                _run_ffmpeg(
                    ffmpeg_bin,
                    "-ss",
                    start,
                    "-i",
                    src,
                    "-an",
                    "-vf",
                    vf,
                    "-frames:v",
                    n_frames,
                    "-c:v",
                    "libx264",
                    "-threads",
                    4,
                    "-preset",
                    "veryfast",
                    "-crf",
                    19,
                    "-bf",
                    0,
                    "-video_track_timescale",
                    fps * 1000,
                    temp_shot,
                )
                streams = probe_streams(temp_shot, ffmpeg_bin)
                check(int(streams[0]["nb_frames"]) == n_frames, f"short source at shot {idx}")
                _run_ffmpeg(ffmpeg_bin, "-i", temp_shot, "-f", "null", "-")
                temp_shot.replace(cached_mp4)
                cached_sha.write_text(sha256_file(cached_mp4), encoding="utf-8")
                rebuilt.append(idx)

            local_link = stage / f"{idx}.mp4"
            local_link.symlink_to(cached_mp4)
            concat_lines.append(f"file '{local_link.name}'\nduration {n_frames / fps:.9f}\n")
            total_frames += n_frames

        cuts_txt = stage / "cuts.txt"
        cuts_txt.write_text("".join(concat_lines), encoding="utf-8")

        expected_dur = total_frames / fps
        audio_streams = probe_streams(audio_path, ffmpeg_bin)
        check(
            abs(float(audio_streams[0]["duration"]) - expected_dur) < audio_tol,
            f"wrong audio length: got {audio_streams[0]['duration']}s vs expected {expected_dur:.3f}s",
        )

        preview_mp4 = dest / "preview.mp4"
        _run_ffmpeg(
            ffmpeg_bin,
            "-f",
            "concat",
            "-safe",
            0,
            "-i",
            cuts_txt,
            "-i",
            audio_path,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            preview_mp4,
        )

        out_streams = probe_streams(preview_mp4, ffmpeg_bin)
        v_stream, a_stream = out_streams[0], out_streams[1]
        check(
            int(v_stream["nb_frames"]) == total_frames
            and (int(v_stream["width"]), int(v_stream["height"])) == (width, height)
            and max(abs(float(s["duration"]) - expected_dur) for s in (v_stream, a_stream)) < 0.04,
            "timeline drift",
        )
        _run_ffmpeg(ffmpeg_bin, "-i", preview_mp4, "-f", "null", "-")

        receipt = dict(
            frames=total_frames,
            fps=fps,
            resolution=f"{width}x{height}",
            seconds=round(expected_dur, 4),
            rebuilt=rebuilt,
            hits=len(plan_data["shots"]) - len(rebuilt),
            video=sha256_file(preview_mp4),
            plan=sha256_file(plan_path),
            mix=sha256_file(audio_path),
            inputs=keys,
        )
        (dest / "receipt.json").write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        verify(plan_path, dest)

        check_report: dict = {"skipped": True, "errors": []}
        if not skip_integrity:
            from edit_integrity import inspect_edit

            check_report = inspect_edit(ffmpeg_bin, preview_mp4, plan_data)
            check_report["expected_frames"] = total_frames
            if check_report["frames"] != total_frames:
                raise ValueError("frame mismatch")
        (dest / "edit-check.json").write_text(
            json.dumps(check_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        dest.rename(out_dir)

    return {"receipt": receipt, "edit_check": check_report, "output_dir": str(out_dir)}


def mix_bed(bed_spec_path: Path, out_wav: Path) -> dict:
    """Run arrange_bed.py from a JSON spec to write a 48kHz stereo mix WAV + report JSON."""
    import numpy as np
    from scipy.io import wavfile
    import arrange_bed

    bed_spec_path = bed_spec_path.resolve()
    out_wav = out_wav.expanduser().resolve()
    spec = json.loads(bed_spec_path.read_text(encoding="utf-8"))
    base = bed_spec_path.parent

    clean = arrange_bed.read(base / spec["clean"])
    voice = arrange_bed.read(base / spec["voice"])
    tracks = {name: arrange_bed.read(base / rel) for name, rel in spec["tracks"].items()}
    sections = [
        (s["track"], float(s["start"]), float(s["end"]), float(s["db"]), float(s["fade"]))
        for s in spec["sections"]
    ]
    anchors = [float(t) for t in spec.get("anchors", [])]

    mixed, report = arrange_bed.arrange(clean, voice, tracks, sections, anchors)
    clipped = np.clip(mixed, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).round().astype(np.int16)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(out_wav, arrange_bed.R, pcm16)
    report_path = out_wav.with_suffix(".report.json")
    payload = {"output_wav": str(out_wav), "sample_rate": arrange_bed.R, "sections": report}
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="纯本机多镜头 30fps 剪辑装配、回执防篡改校验与分轨踩点配乐工具"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_asm = sub.add_parser("assemble", help="按 plan.json 本机拼装多镜头 preview.mp4 + 完整性检查")
    p_asm.add_argument("plan", type=Path, help="镜头计划 JSON（默认同目录同名 .wav 为混音轨）")
    p_asm.add_argument("output", type=Path, help="新建输出目录（不存在的目录路径）")
    p_asm.add_argument("--skip-integrity", action="store_true", help="跳过逐帧循环与音画边界复核")

    p_ver = sub.add_parser("verify", help="复核已有输出目录的 receipt.json 防篡改摘要")
    p_ver.add_argument("plan", type=Path, help="镜头计划 JSON")
    p_ver.add_argument("output", type=Path, help="已生成的输出目录")

    p_mix = sub.add_parser("mix", help="按 bed.json 自动踩点贴合 BGM 并做人声闪避，输出 48kHz 立体声 WAV")
    p_mix.add_argument("bed_spec", type=Path, help="分轨配乐计划 JSON")
    p_mix.add_argument("output_wav", type=Path, help="输出 48kHz 立体声 WAV 路径")

    args = parser.parse_args(argv)
    if args.cmd == "assemble":
        res = assemble(args.plan, args.output, skip_integrity=args.skip_integrity)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 1 if res["edit_check"].get("errors") else 0
    if args.cmd == "verify":
        receipt = verify(args.plan, args.output)
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "mix":
        payload = mix_bed(args.bed_spec, args.output_wav)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
