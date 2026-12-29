"""
镜头冲击与运动模糊转场层（基于 Cinetic Studio fx.py + OpenCV，零掉帧）：
- impact_shake: 痛点/爆点瞬间高频微抖 + 轻度运动模糊
- zoom_punch:   核心数字/反转瞬间弹簧冲击缩放
- flash_hit:    大反差切换柔白闪光冲击
- blend_transition: 真方向运动模糊甩镜 / 缩放推进 / 柔闪转场
- make_frosted_24fps_bg: 保证原生 1.0x 24fps 零掉帧的磨砂通透背景生成器
"""
import math
import pathlib
import subprocess
import cv2
import numpy as np
from cinetic_bridge import FFMPEG, clamp, ease_out_cubic, pulse_scale


def _motion_blur_kernel(ksize: int, angle_deg: float) -> np.ndarray:
    ksize = max(3, int(ksize) | 1)
    k = np.zeros((ksize, ksize), dtype=np.float32)
    k[ksize // 2, :] = 1.0
    m = cv2.getRotationMatrix2D((ksize / 2.0 - 0.5, ksize / 2.0 - 0.5), angle_deg, 1.0)
    k = cv2.warpAffine(k, m, (ksize, ksize))
    s = k.sum()
    return k / s if s > 0 else k


def apply_camera_fx(frame_bgr: np.ndarray, t: float, fx_events: list[dict]) -> np.ndarray:
    """
    Apply active per-frame camera FX (shake, zoom_punch, flash_hit) smoothly.
    fx_event examples:
      {"type": "impact_shake", "start": 1.2, "dur": 0.28, "amp": 10}
      {"type": "zoom_punch",   "start": 4.5, "dur": 0.34, "peak": 0.09}
      {"type": "flash_hit",    "start": 36.8, "dur": 0.22, "peak": 0.65}
    """
    h, w = frame_bgr.shape[:2]
    dx, dy, rot, scale = 0.0, 0.0, 0.0, 1.0
    blur_amp = 0.0
    flash_a = 0.0

    for ev in fx_events:
        st = float(ev["start"])
        dur = float(ev.get("dur", 0.30))
        if t < st or t > st + dur:
            continue
        age = t - st
        p = age / max(dur, 1e-4)
        kind = ev["type"]

        if kind == "impact_shake":
            amp = float(ev.get("amp", 10.0))
            decay = math.exp(-4.2 * p) * (1.0 - p)
            dx += math.sin(age * 68.0) * amp * decay
            dy += math.cos(age * 83.0) * (amp * 0.72) * decay
            rot += math.sin(age * 52.0) * (amp * 0.09) * decay
            scale = max(scale, 1.0 + (amp * 0.0045) * decay)  # overscan prevents black edges!
            blur_amp = max(blur_amp, amp * decay)

        elif kind == "zoom_punch":
            peak = float(ev.get("peak", 0.08))
            scale *= pulse_scale(age, dur=dur, peak=peak)

        elif kind == "flash_hit":
            peak = float(ev.get("peak", 0.62))
            # Sharp attack, smooth exponential glow decay
            if p < 0.22:
                flash_a = max(flash_a, peak * (p / 0.22))
            else:
                flash_a = max(flash_a, peak * ((1.0 - (p - 0.22) / 0.78) ** 1.8))

    out = frame_bgr
    if abs(dx) > 0.2 or abs(dy) > 0.2 or abs(rot) > 0.02 or abs(scale - 1.0) > 0.001:
        # Ensure slight overscan whenever shaking so borders never show black
        need_scale = max(scale, 1.0 + (abs(dx) * 2.2) / w + (abs(dy) * 2.2) / h + abs(rot) * 0.02)
        M = cv2.getRotationMatrix2D((w * 0.5, h * 0.5), rot, need_scale)
        M[0, 2] += dx
        M[1, 2] += dy
        out = cv2.warpAffine(out, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        if blur_amp > 3.5:
            k = _motion_blur_kernel(int(min(13, blur_amp * 0.7)), math.degrees(math.atan2(dy, dx + 1e-4)))
            out = cv2.filter2D(out, -1, k)

    if flash_a > 0.01:
        # Cool-white clean flash (never yellow!)
        white = np.full_like(out, (255, 252, 248), dtype=np.uint8)
        out = cv2.addWeighted(out, 1.0 - flash_a, white, flash_a, 0)

    return out


def blend_transition(fa: np.ndarray, fb: np.ndarray, p: float, style: str = "zoom_blur") -> np.ndarray:
    """
    Smooth real motion-blur transition between frame A and frame B (p in [0, 1]).
    Styles: 'zoom_blur' | 'whip_left' | 'whip_up' | 'flash_cut' | 'crossfade'
    """
    p = clamp(p)
    h, w = fa.shape[:2]

    if style == "crossfade":
        return cv2.addWeighted(fa, 1.0 - p, fb, p, 0)

    if style == "flash_cut":
        base = fa if p < 0.5 else fb
        # Clean cool-white exposure bridge
        fl = math.sin(math.pi * p) ** 1.2 * 0.82
        white = np.full_like(base, (255, 252, 248), dtype=np.uint8)
        return cv2.addWeighted(base, 1.0 - fl, white, fl, 0)

    if style == "zoom_blur":
        # Push A in rapidly -> pull B settle from slightly enlarged with directional blur at midpoint
        mid_blur = math.sin(math.pi * p)
        if p < 0.5:
            q = p * 2.0
            sc = 1.0 + 0.16 * (q ** 2)
            M = cv2.getRotationMatrix2D((w * 0.5, h * 0.5), 0, sc)
            img = cv2.warpAffine(fa, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        else:
            q = (p - 0.5) * 2.0
            sc = 1.14 - 0.14 * ease_out_cubic(q)
            M = cv2.getRotationMatrix2D((w * 0.5, h * 0.5), 0, sc)
            img = cv2.warpAffine(fb, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        if mid_blur > 0.15:
            # Blend subtle cross-dissolve + fast blur right around swap frame
            other = fb if p < 0.5 else fa
            alpha = 0.5 * (mid_blur ** 2)
            img = cv2.addWeighted(img, 1.0 - alpha, other, alpha, 0)
            ks = max(3, int(mid_blur * 19) | 1)
            img = cv2.GaussianBlur(img, (ks, ks), 0)
        return img

    if style in ("whip_left", "whip_up"):
        # Smooth cubic slide + true directional motion blur
        ep = ease_out_cubic(p)
        mid_blur = math.sin(math.pi * p)
        out = np.empty_like(fa)
        if style == "whip_left":
            shift = int(round(ep * w))
            if shift < w:
                out[:, :w - shift] = fa[:, shift:]
            if shift > 0:
                out[:, w - shift:] = fb[:, :shift]
            ang = 0.0
        else:
            shift = int(round(ep * h))
            if shift < h:
                out[:h - shift, :] = fa[shift:, :]
            if shift > 0:
                out[h - shift:, :] = fb[:shift, :]
            ang = 90.0
        if mid_blur > 0.15:
            k = _motion_blur_kernel(int(3 + mid_blur * 26), ang)
            out = cv2.filter2D(out, -1, k)
        return out

    return cv2.addWeighted(fa, 1.0 - p, fb, p, 0)


def apply_jump_cuts(frame_bgr: np.ndarray, t: float, jump_cuts: list[dict] | None) -> np.ndarray:
    """
    Pure JSON-driven smooth continuous push-ins (Ken Burns) or optional step framing.
    Preferred mode (zero abrupt mid-sentence jumps!):
      - Smooth linear/eased zoom: {"start": 10.3, "end": 17.55, "linear": true, "keyframes": [[10.3, 1.0, 540, 620], [17.55, 1.06, 540, 620]]}
    """
    if not jump_cuts:
        return frame_bgr
    h, w = frame_bgr.shape[:2]
    sc = 1.0
    ax, ay = w * 0.5, h * 0.5
    matched = False
    for ev in jump_cuts:
        st, ed = float(ev["start"]), float(ev["end"])
        if st <= t < ed:
            kfs = ev.get("keyframes")
            is_lin = bool(ev.get("linear", False))
            if kfs and len(kfs) >= 2:
                ts = [float(k[0]) for k in kfs]
                scs = [float(k[1]) for k in kfs]
                axs = [float(k[2]) if len(k) > 2 else w * 0.5 for k in kfs]
                ays = [float(k[3]) if len(k) > 3 else h * 0.5 for k in kfs]
                if t <= ts[0]:
                    sc, ax, ay = scs[0], axs[0], ays[0]
                elif t >= ts[-1]:
                    sc, ax, ay = scs[-1], axs[-1], ays[-1]
                else:
                    for i in range(len(ts) - 1):
                        if ts[i] <= t <= ts[i + 1]:
                            raw_p = (t - ts[i]) / max(ts[i + 1] - ts[i], 1e-4)
                            p = clamp(raw_p) if is_lin else ease_out_cubic(raw_p)
                            sc = scs[i] + (scs[i + 1] - scs[i]) * p
                            ax = axs[i] + (axs[i + 1] - axs[i]) * p
                            ay = ays[i] + (ays[i + 1] - ays[i]) * p
                            break
            else:
                sc = float(ev.get("scale", 1.0))
                anc = ev.get("anchor", [w * 0.5, h * 0.5])
                ax, ay = float(anc[0]), float(anc[1])
            matched = True
            break
    if not matched or abs(sc - 1.0) < 0.0005:
        return frame_bgr
    tx = ax * (1.0 - sc)
    ty = ay * (1.0 - sc)
    tx = max(w * (1.0 - sc), min(0.0, tx))
    ty = max(h * (1.0 - sc), min(0.0, ty))
    M = np.array([[sc, 0.0, tx], [0.0, sc, ty]], dtype=np.float32)
    return cv2.warpAffine(frame_bgr, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


def make_frosted_24fps_bg(src_mp4: pathlib.Path, target_dur: float, out_mp4: pathlib.Path,
                          w: int = 1080, h: int = 1920, fps: int = 24):
    """Build guaranteed native 1.0x 24fps zero-stutter frosted clinic bokeh backdrop."""
    # Ping-pong crossfade at exact 1.0x speed so zero frame duplication occurs
    cmd = [
        FFMPEG, "-y", "-i", str(src_mp4),
        "-filter_complex",
        f"[0:v]scale={w}:{h}:flags=lanczos:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps},"
        f"trim=0:3.96,setpts=PTS-STARTPTS,gblur=sigma=18,"
        f"eq=brightness=0.075:contrast=0.94:saturation=0.82:gamma=1.08,colorbalance=rs=-0.015:bs=0.025,"
        f"format=yuv420p,split[vf][vr0];"
        f"[vr0]reverse,setpts=PTS-STARTPTS[vr];"
        f"[vf][vr]xfade=transition=fade:duration=0.60:offset=3.36,loop=-1:size=175:start=0,"
        f"trim=0:{target_dur:.3f},setpts=PTS-STARTPTS,format=yuv420p[vout]",
        "-map", "[vout]", "-t", f"{target_dur:.3f}",
        "-an", "-c:v", "libx264", "-crf", "16", "-preset", "medium", str(out_mp4)
    ]
    subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
