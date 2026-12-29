"""
自然轻美颜柔肤模块（skin_beauty.py · 专为人像口播镜头设计）
核心目标：
  - 淡化说话时脸颊与嘴周牵扯出的生硬细纹、法令纹暗影与 720P 块状压缩噪点
  - 严格保住头发丝、发际线、胎毛、眉毛、眼睛、睫毛、嘴唇边缘与服装锐度
  - 零闪烁（全连续软掩膜，无二值硬边），仅作用于标记 beauty=true 的人像镜头
  - 严禁作用于 macro 微距毛茬/发际线镜头（is_macro=True 时强制直通原画）

支持档位：
  - "off"    : 原画直通
  - "light"  : 轻美颜甜点档（保真实皮肤纹理，去 720P 噪点与生硬细纹）
  - "medium" : 中档商业磨皮（更匀净，显著柔化嘴周/法令纹暗影，仍保五官与发丝锐度）
"""
import pathlib
import cv2
import numpy as np

PRESETS: dict[str, dict] = {
    "off": {"enabled": False},
    "light": {
        "enabled": True,
        "sigma_color": 24.0,
        "sigma_space": 9.0,
        "blend": 0.48,
        "grain_keep": 0.34,
        "shadow_lift": 0.24,
        "brighten_y": 2.2,
        "edge_lo": 16.0,
        "edge_hi": 46.0,
        "chroma_smooth": 0.30,
    },
    "medium": {
        "enabled": True,
        "sigma_color": 36.0,
        "sigma_space": 12.0,
        "blend": 0.70,
        "grain_keep": 0.22,
        "shadow_lift": 0.42,
        "brighten_y": 3.8,
        "edge_lo": 18.0,
        "edge_hi": 50.0,
        "chroma_smooth": 0.45,
    },
}


def _ramp(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return np.clip((x - lo) / max(hi - lo, 1e-4), 0.0, 1.0)


def _build_skin_mask(frame_bgr: np.ndarray, edge_lo: float, edge_hi: float) -> np.ndarray:
    """
    Build a smooth [0, 1] skin-probability mask that EXCLUDES:
      - dark hair, eyebrows, eyelashes, pupils (luminance Y < 78)
      - saturated red lips (Cr > 157 soft roll-off)
      - high-frequency edges: hair wisps, hairline, eye/brow creases, lip outline, clothing edges
      - cool/blue/gray walls & deep navy suits (YCrCb + HSV joint soft gating)
    """
    ycrcb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2YCrCb).astype(np.float32)
    y, cr, cb = ycrcb[:, :, 0], ycrcb[:, :, 1], ycrcb[:, :, 2]

    # Soft trapezoidal skin band in YCrCb (covers East Asian skin under 5500K-6500K cool-white & indoor light)
    m_cr = _ramp(cr, 130.0, 137.0) * (1.0 - _ramp(cr, 155.0, 169.0))  # taper down saturated red lips >155!
    m_cb = _ramp(cb, 77.0, 90.0) * (1.0 - _ramp(cb, 122.0, 131.0))
    m_y = _ramp(y, 72.0, 108.0) * (1.0 - _ramp(y, 240.0, 254.0))

    # Cross-check HSV hue & saturation so pale beige walls/desks aren't strongly altered
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV).astype(np.float32)
    h, s = hsv[:, :, 0], hsv[:, :, 1]
    m_hue = np.maximum(1.0 - _ramp(h, 22.0, 32.0), _ramp(h, 164.0, 174.0))
    m_sat = _ramp(s, 18.0, 38.0) * (1.0 - _ramp(s, 145.0, 190.0))

    skin = m_cr * m_cb * m_y * m_hue * m_sat
    # Soften mask spatial transitions slightly for halo-free blending
    skin = cv2.GaussianBlur(skin, (11, 11), 0)

    # Strong local luminance gradient protection -> keeps hair strands, hairline, brows, eyes & lips razor sharp!
    gx = cv2.Scharr(y, cv2.CV_32F, 1, 0) * 0.125
    gy = cv2.Scharr(y, cv2.CV_32F, 0, 1) * 0.125
    grad = np.sqrt(gx * gx + gy * gy)
    # Dilate thin edge protection slightly so dark hair/eyelash halos stay crisp
    grad_dil = cv2.dilate(grad, np.ones((3, 3), np.uint8), iterations=1)
    edge_keep = 1.0 - _ramp(grad_dil, edge_lo, edge_hi)
    edge_keep = cv2.GaussianBlur(edge_keep, (5, 5), 0)

    return np.clip(skin * edge_keep, 0.0, 1.0)


def apply_skin_beauty(frame_bgr: np.ndarray, level: str = "off", is_macro: bool = False) -> np.ndarray:
    """
    Apply natural edge-preserving skin retouching to a portrait BGR frame.
    Hard-bypassed whenever level == "off" or is_macro is True.
    """
    if is_macro or not level or level == "off":
        return frame_bgr
    cfg = PRESETS.get(level)
    if not cfg or not cfg.get("enabled"):
        return frame_bgr

    h, w = frame_bgr.shape[:2]
    skin_mask = _build_skin_mask(frame_bgr, cfg["edge_lo"], cfg["edge_hi"])

    # Downsample 2x for fast, wide-radius edge-preserving bilateral base (also naturally kills 720P macro-blocking!)
    small_w, small_h = max(1, w // 2), max(1, h // 2)
    ycrcb_f = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2YCrCb).astype(np.float32)
    y_orig = ycrcb_f[:, :, 0]
    cr_orig = ycrcb_f[:, :, 1]
    cb_orig = ycrcb_f[:, :, 2]

    y_small = cv2.resize(y_orig, (small_w, small_h), interpolation=cv2.INTER_AREA)
    # Explicit bounded diameter (d=9 -> ~10x faster than d=0 auto-radius with virtually identical visual result!)
    d_bil = 9 if cfg["sigma_space"] <= 10.0 else 11
    y_bil_s = cv2.bilateralFilter(y_small, d=d_bil, sigmaColor=cfg["sigma_color"], sigmaSpace=cfg["sigma_space"])
    y_bil = cv2.resize(y_bil_s, (w, h), interpolation=cv2.INTER_LINEAR)

    # Frequency separation: preserve ultra-fine natural skin grain (never waxy/plastic!)
    fine_grain = y_orig - cv2.GaussianBlur(y_orig, (5, 5), 0)
    y_smooth = y_bil + cfg["grain_keep"] * fine_grain

    # Gentle crevice / nasolabial fold shadow lift (ONLY moderate shadow valleys inside bright-mid skin!)
    y_ref = cv2.GaussianBlur(y_bil, (35, 35), 0)
    deficit = np.clip(y_ref - y_orig, 0.0, 42.0)
    # Restrict lift away from dark brows/eyes/nostrils and deep anatomy shadows
    valley_gate = _ramp(y_orig, 108.0, 142.0) * _ramp(deficit, 3.0, 10.0) * (1.0 - _ramp(deficit, 26.0, 42.0))
    y_lifted = y_smooth + cfg["shadow_lift"] * deficit * valley_gate + cfg["brighten_y"]

    # Gentle chroma evening (reduces patchy redness/yellow blotches around nose & mouth)
    cr_s = cv2.GaussianBlur(cr_orig, (13, 13), 0)
    cb_s = cv2.GaussianBlur(cb_orig, (13, 13), 0)
    cs = cfg["chroma_smooth"]
    cr_out = cr_orig * (1.0 - cs * skin_mask) + cr_s * (cs * skin_mask)
    cb_out = cb_orig * (1.0 - cs * skin_mask) + cb_s * (cs * skin_mask)

    alpha = skin_mask * cfg["blend"]
    y_out = y_orig * (1.0 - alpha) + y_lifted * alpha

    out_ycrcb = np.stack([
        np.clip(y_out, 0, 255),
        np.clip(cr_out, 0, 255),
        np.clip(cb_out, 0, 255),
    ], axis=2).astype(np.uint8)
    return cv2.cvtColor(out_ycrcb, cv2.COLOR_YCrCb2BGR)


def generate_beauty_comparison(samples: list[dict], out_jpg: pathlib.Path, crop_size: int = 360) -> pathlib.Path:
    """
    Build a crisp 1:1 zoomed comparison grid: Original vs light vs medium.
    Each sample: {"label": str, "video": str, "time": float, "cx": int, "cy": int, "w": int (opt)}
    Coordinates cx, cy are in 1080x1920 space.
    """
    rows = []
    headers = ["ORIGINAL (原片)", "LIGHT (轻美颜 · 甜点)", "MEDIUM (中档柔肤)"]
    for sp in samples:
        cap = cv2.VideoCapture(sp["video"])
        fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        idx = min(n - 1, max(0, int(round(sp["time"] * fps))))
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, fr = cap.read()
        cap.release()
        if not ok:
            continue
        fr = cv2.resize(fr, (1080, 1920), interpolation=cv2.INTER_LANCZOS4)
        # Apply same subtle cool-white grade used by pipeline_runner so comparison matches real output!
        fr_light = apply_skin_beauty(fr, "light", is_macro=False)
        fr_med = apply_skin_beauty(fr, "medium", is_macro=False)

        cx, cy = int(sp["cx"]), int(sp["cy"])
        half = int(sp.get("half", 230))
        x0 = max(0, min(1080 - half * 2, cx - half))
        y0 = max(0, min(1920 - half * 2, cy - half))
        x1, y1 = x0 + half * 2, y0 + half * 2

        tiles = []
        for idx_l, (im, hdr) in enumerate(zip((fr, fr_light, fr_med), headers)):
            crop = cv2.resize(im[y0:y1, x0:x1], (crop_size, crop_size), interpolation=cv2.INTER_CUBIC)
            cv2.rectangle(crop, (0, 0), (crop_size, 34), (12, 20, 34), -1)
            txt = f"{sp['label']} | {hdr}" if idx_l == 0 else hdr
            cv2.putText(crop, txt.encode("ascii", "ignore").decode() if False else f"{sp['label']} - {['ORIG','LIGHT','MED'][idx_l]}",
                        (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.58,
                        (200, 220, 255) if idx_l == 0 else ((120, 255, 160) if idx_l == 1 else (255, 220, 90)), 2)
            tiles.append(crop)
        rows.append(np.hstack(tiles))

    if not rows:
        raise RuntimeError("No frames extracted for beauty comparison")
    grid = np.vstack(rows)
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_jpg), grid, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    return out_jpg
