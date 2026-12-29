"""FFmpeg / ffprobe 适配器。需要带 libass 的构建。"""
from __future__ import annotations

import json
import re
import shutil
from functools import lru_cache
from pathlib import Path

from capeng.core.util import CmdError, sh

DEFAULT_DIRS = ["/opt/homebrew/opt/ffmpeg-full/bin", "/opt/homebrew/bin", "/usr/local/bin"]


@lru_cache(maxsize=None)
def _has_filter(ffmpeg: str, name: str) -> bool:
    out = sh([ffmpeg, "-hide_banner", "-filters"], timeout=30).stdout
    return re.search(rf"^\s*\S+\s+{re.escape(name)}\s", out, re.M) is not None


def bins(settings) -> tuple[str, str]:
    dirs = settings.get("ffmpeg_dirs") or DEFAULT_DIRS
    cands = [Path(d) / "ffmpeg" for d in dirs]
    which = shutil.which("ffmpeg")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.exists() and _has_filter(str(c), "subtitles"):
            probe = c.with_name("ffprobe")
            return str(c), str(probe if probe.exists() else "ffprobe")
    raise CmdError("找不到带字幕滤镜（libass）的 ffmpeg。使用 Homebrew 时执行：brew install ffmpeg-full")


def version(settings) -> str:
    ff, _ = bins(settings)
    return sh([ff, "-version"], timeout=20).stdout.splitlines()[0]


def probe(settings, path: Path) -> dict:
    _, fp = bins(settings)
    out = sh([fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
             timeout=60).stdout
    data = json.loads(out)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise CmdError(f"没有视频流：{path}")
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    # Auto-rotation happens before scaling. Choose cover/blur in display coordinates.
    angle = next((s["rotation"] for s in v.get("side_data_list", []) if "rotation" in s),
                 v.get("tags", {}).get("rotate", 0))
    width, height = int(v["width"]), int(v["height"])
    if round(float(angle or 0)) % 180 == 90:
        width, height = height, width
    return {
        "width": width, "height": height,
        "fps": round(fps, 3) if fps > 0 else 30.0,
        "duration": float(data.get("format", {}).get("duration") or 0),
        "has_audio": a is not None,
        "audio_rate": int(a["sample_rate"]) if a else None,
    }


def run(settings, args: list[str], cwd: Path | None = None, timeout: float = 1800) -> str:
    ff, _ = bins(settings)
    return sh([ff, "-hide_banner", "-nostdin", "-y", *args], cwd=cwd, timeout=timeout).stderr


def measure_loudnorm(settings, path: Path, I: float, TP: float, LRA: float) -> dict:
    """两遍 loudnorm 的第一遍：测量。"""
    err = run(settings, ["-i", str(path), "-vn", "-af",
                         f"loudnorm=I={I}:TP={TP}:LRA={LRA}:print_format=json", "-f", "null", "-"])
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if not m:
        raise CmdError("loudnorm 测量失败，没拿到 JSON")
    return json.loads(m.group(0))


def integrated_lufs(settings, path: Path) -> float:
    err = run(settings, ["-i", str(path), "-vn", "-af", "ebur128", "-f", "null", "-"])
    vals = re.findall(r"^\s*I:\s*(-?[\d.]+)\s*LUFS", err, re.M)
    if not vals:
        raise CmdError("ebur128 没有测出整体响度")
    return float(vals[-1])
