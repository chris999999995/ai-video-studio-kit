"""
Cinetic Studio 3.1 桥接层：
- 自动挂载 vendor/cinetic/skills/cinetic-studio/scripts 与本机 FFmpeg 9.0.1 PATH
- 提供 Skia PingFang SC 中文字体缓存、弹簧物理缓动曲线与高速 RGBA->BGR 合成
"""
import math
import os
import pathlib
import sys
import numpy as np
import skia

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
CINETIC_SCRIPTS = BASE_DIR / "vendor/cinetic/skills/cinetic-studio/scripts"
AUDIO_LIB = (
    pathlib.Path(os.environ["STUDIO_ASSETS_DIR"]).expanduser()
    if os.environ.get("STUDIO_ASSETS_DIR")
    else BASE_DIR.parent / "通用后期素材库"
)
import shutil as _shutil
FFMPEG_DIR = os.environ.get("FFMPEG_DIR", "")
FFMPEG = f"{FFMPEG_DIR}/ffmpeg" if FFMPEG_DIR else (_shutil.which("ffmpeg") or "ffmpeg")
FFPROBE = f"{FFMPEG_DIR}/ffprobe" if FFMPEG_DIR else (_shutil.which("ffprobe") or "ffprobe")

if FFMPEG_DIR and FFMPEG_DIR not in os.environ.get("PATH", ""):
    os.environ["PATH"] = f"{FFMPEG_DIR}:{os.environ.get('PATH', '')}"
if str(CINETIC_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(CINETIC_SCRIPTS))

# Directly expose vetted Cinetic Studio 3.1 core modules
import stage as cinetic_stage  # noqa: E402
import fx as cinetic_fx        # noqa: E402
import rhythm as cinetic_rhythm  # noqa: E402
import review as cinetic_review  # noqa: E402

_TF_CACHE: dict[str, skia.Typeface] = {}


def get_cn_typeface(weight: str = "bold") -> skia.Typeface:
    if weight not in _TF_CACHE:
        styles = {
            "heavy": skia.FontStyle(800, 5, skia.FontStyle.kUpright_Slant),
            "bold": skia.FontStyle.Bold(),
            "semibold": skia.FontStyle(600, 5, skia.FontStyle.kUpright_Slant),
            "medium": skia.FontStyle(500, 5, skia.FontStyle.kUpright_Slant),
            "regular": skia.FontStyle.Normal(),
        }
        tf = skia.Typeface("PingFang SC", styles.get(weight, skia.FontStyle.Bold()))
        if tf is None:
            tf = skia.Typeface("Hiragino Sans GB", skia.FontStyle.Bold())
        _TF_CACHE[weight] = tf
    return _TF_CACHE[weight]


def font_cn(size: float, weight: str = "bold") -> skia.Font:
    f = skia.Font(get_cn_typeface(weight), float(size))
    f.setSubpixel(True)
    f.setEdging(skia.Font.Edging.kAntiAlias)
    return f


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else (hi if x > hi else x)


def ease_out_cubic(p: float) -> float:
    p = clamp(p)
    return 1.0 - (1.0 - p) ** 3


def ease_out_back(p: float, s: float = 1.70158) -> float:
    p = clamp(p)
    t = p - 1.0
    return 1.0 + (s + 1.0) * (t ** 3) + s * (t ** 2)


def spring_pop(age: float, dur: float = 0.28, damping: float = 5.5, freq: float = 14.0) -> float:
    """Real underdamped spring 0 -> ~1.16 -> 1.0 for punchy Douyin pop-ins."""
    if age <= 0:
        return 0.0
    if age >= dur * 2.6:
        return 1.0
    p = age / max(dur, 1e-4)
    return max(0.0, 1.0 - math.exp(-damping * p) * math.cos(freq * p))


def pulse_scale(age: float, dur: float = 0.30, peak: float = 0.14) -> float:
    """Quick elastic pulse 1.0 -> 1.0+peak -> 1.0 on keyword hit."""
    if age <= 0 or age >= dur:
        return 1.0
    p = age / dur
    return 1.0 + peak * math.sin(math.pi * (p ** 0.7)) * math.exp(-2.2 * p)


def composite_skia_over_bgr(frame_bgr: np.ndarray, surf: skia.Surface) -> np.ndarray:
    """Fast vectorized premultiplied/straight alpha composite of Skia RGBA onto OpenCV BGR."""
    rgba = surf.toarray()  # H x W x 4 (uint8, R,G,B,A on macOS default kRGBA_8888)
    a = rgba[:, :, 3]
    if not np.any(a):
        return frame_bgr
    # Crop to bounding box of non-transparent pixels for 3-5x speedup!
    ys, xs = np.nonzero(a)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    sub_rgba = rgba[y0:y1, x0:x1]
    alpha = (sub_rgba[:, :, 3:4].astype(np.float32)) / 255.0
    fg_bgr = sub_rgba[:, :, [2, 1, 0]].astype(np.float32)
    bg_bgr = frame_bgr[y0:y1, x0:x1].astype(np.float32)
    out = frame_bgr.copy()
    out[y0:y1, x0:x1] = np.clip(fg_bgr * alpha + bg_bgr * (1.0 - alpha), 0, 255).astype(np.uint8)
    return out
