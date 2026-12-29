"""
后期 20% 轻度光影黏合模块（light_glue.py）
定位：前期（Nano Banana 首帧 + happywan）解决 80% 真实环境光/反射/溢色，
     后期仅补最后 20% 光学镜头质感与跨镜传感器统一，严禁重打光或引入闪烁：
  1. 极轻高光柔晕（Subtle Optical Highlight Bloom）：对高亮区（Y > 212）做极克制柔光漫射，
     让窗光/发丝反光边缘带出自然相机光学包覆感，绝不冲淡暗部对比。
  2. 极细微传感器自然颗粒（Micro CMOS Grain）：在人像与背景共用同一层极轻亮度微颗粒，
     破除 AI 生成面的「塑料平滑感」，同时严格保护发丝与微距细节锐度（0 闪烁、不糊细节）。

支持档位：
  - "off"    : 直通原画
  - "subtle" : 默认 20% 轻度黏合（bloom=0.055, grain_sigma=1.5）
"""
import cv2
import numpy as np

GLUE_PRESETS: dict[str, dict] = {
    "off": {"enabled": False},
    "subtle": {
        "enabled": True,
        "bloom_thresh": 214.0,
        "bloom_strength": 0.055,
        "bloom_sigma": 18.0,
        "grain_sigma": 1.4,
    },
}


def apply_light_glue(frame_bgr: np.ndarray, level: str = "off", frame_idx: int = 0,
                     is_macro: bool = False) -> np.ndarray:
    """
    Apply subtle optical highlight bloom + ultra-fine sensor micro-grain (20% post lighting glue).
    Zero flicker, never re-lights shadows, safe on both portrait and indoor shots.
    On macro shots, bloom is halved and grain kept minimal to preserve 1-2mm stubble crispness.
    """
    if not level or level == "off":
        return frame_bgr
    cfg = GLUE_PRESETS.get(level)
    if not cfg or not cfg.get("enabled"):
        return frame_bgr

    h, w = frame_bgr.shape[:2]
    f = frame_bgr.astype(np.float32)

    # 1. Subtle Optical Highlight Bloom (computed at 1/4 res for silky wide halation & fast speed)
    bloom_str = cfg["bloom_strength"] * (0.45 if is_macro else 1.0)
    if bloom_str > 0.001:
        small = cv2.resize(f, (w // 4, h // 4), interpolation=cv2.INTER_AREA)
        # Extract soft highlight knee above threshold (no hard binary edge -> zero flicker!)
        luma = small[:, :, 0] * 0.114 + small[:, :, 1] * 0.587 + small[:, :, 2] * 0.299
        knee = np.clip((luma - cfg["bloom_thresh"]) / (255.0 - cfg["bloom_thresh"] + 1e-4), 0.0, 1.0)
        hi = small * knee[:, :, None]
        hi_blur = cv2.GaussianBlur(hi, (0, 0), sigmaX=cfg["bloom_sigma"] * 0.25)
        bloom = cv2.resize(hi_blur, (w, h), interpolation=cv2.INTER_LINEAR)
        # Screen-like additive soft wrap (never clips or muddies shadows)
        f = f + bloom * bloom_str * (1.0 - f / 255.0) * 1.4

    # 2. Ultra-fine organic luminance micro-grain (deterministic per frame_idx -> repeatable renders)
    g_sig = cfg["grain_sigma"] * (0.55 if is_macro else 1.0)
    if g_sig > 0.05:
        rng = np.random.default_rng(20261227 + int(frame_idx) * 131)
        # Generate at half-res and upsample slightly for filmic organic grain (not harsh 1px digital noise)
        g_small = rng.normal(0.0, g_sig, size=(h // 2, w // 2)).astype(np.float32)
        grain = cv2.resize(g_small, (w, h), interpolation=cv2.INTER_LINEAR)[:, :, None]
        # Attenuate grain gently in deep blacks and pure specular highlights
        luma_full = (f[:, :, 0] * 0.114 + f[:, :, 1] * 0.587 + f[:, :, 2] * 0.299) / 255.0
        mid_weight = np.clip(4.0 * luma_full * (1.0 - luma_full), 0.15, 1.0)[:, :, None]
        f = f + grain * mid_weight

    return np.clip(f, 0.0, 255.0).astype(np.uint8)
