#!/usr/bin/env python3
"""
内容能力底座 · 统一事件驱动动效渲染流水线 v2.3（pipeline_runner.py）
纯 JSON 驱动，零硬编码一次性脚本。支持：
  1. 分镜预处理：vo / lipsync（0 帧锁死音画同速）/ vo_concat / frosted_24fps / optical_flow_vo / raw（含 endcard_hold 跳过黑帧稳停）
     + 女声窄带动态共振抑制去刺耳（voice_deharsh，1.0–3.9 kHz）与女声超速告警（female_voice + speed > 1.05）
     + 720P→1080P 升采样自动微锐化（upscale_sharpen，短边 < 1080 自动接 unsharp=3:3:0.42:3:3:0.0）
  2. 可开关自然轻美颜 skin_beauty（"off"|"light"|"medium"，仅作用于 beauty=true 的人像镜头，严禁作用于 macro）
  3. 标准化 JSON 转化积木：
     - static_price_screens（零跳数静态大字 3 屏价格卡，文案 100% 由 JSON 传入）
     - centered_trust_cards（居中半透磨砂背书大卡）
     - frosted_tags（全片克制单行磨砂标签）
     - tracked_magnifiers（避开右半脸毛流发箍的自动红标跟踪放大镜）
     - oval_callouts（支持关键帧与倾角贴合发际线的柔和虚线椭圆）
     - jump_cuts（100%/112% 长口播轻切 & 平滑推近）
     - caption_style（"outline_clean" | 预留 "minimal_cinema" | 兼容旧 A/B 模式）
     - caption_suppress_ranges（居中大卡期间自动抑制底部重复字幕）
  4. 默认干净硬切，仅渲染 JSON 显式声明的克制转场（whip_left/whip_up/zoom_blur/flash_cut/crossfade/bands_h/bands_v）
  5. 峰值对齐真采样 SFX + 侧链强避让 BGM -> -14.0 LUFS
  6. 升级版 qc_gate.py v2.3：解耦行业词表 + 多画幅多帧率支持 + blackdetect 0 黑帧 + 卡片限额与字幕重合告警 + 16 帧验收拼图
"""
from __future__ import annotations
import argparse
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import cv2
import numpy as np
import skia

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from cinetic_bridge import FFMPEG, cinetic_fx, clamp, composite_skia_over_bgr, ease_out_cubic
from camera_fx import apply_camera_fx, apply_jump_cuts, blend_transition, make_frosted_24fps_bg
from douyin_overlays import (
    draw_animated_price_card,
    draw_centered_trust_card,
    draw_comic_sticker,
    draw_frosted_tag,
    draw_kinetic_caption,
    draw_oval_callout,
    draw_static_price_screens,
    draw_tracked_magnifier,
    track_red_marker_frames,
)
from skin_beauty import apply_skin_beauty
from light_glue import apply_light_glue
from audio_mixer import mix_master_audio
from voice_deharsh import deharsh_wav_file
from qc_gate import add_delivery_options, check_spec, file_hash, inspect_existing, run_qc, timeline_hash

W, H, FPS = 1080, 1920, 24
GRADE_COOL = "eq=brightness=0.038:contrast=1.03:saturation=1.02:gamma=1.06,colorbalance=rs=-0.012:gs=0.002:bs=0.015:rm=-0.008:bm=0.010"
GRADE_MACRO = "eq=brightness=0.032:contrast=1.04:saturation=1.02:gamma=1.05,colorbalance=rs=-0.010:bs=0.012"
UPSCALE_SHARPEN_VF = "unsharp=3:3:0.42:3:3:0.0"


def probe_video_dims(p: pathlib.Path) -> tuple[int, int]:
    cap = cv2.VideoCapture(str(p))
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    cap.release()
    return w, h


def _resolve_deharsh_strength(val) -> float:
    if isinstance(val, bool):
        return 1.0 if val else 0.0
    if isinstance(val, (int, float)) and float(val) > 0:
        return float(val)
    return 0.0


def _upscale_sharpen_filter(src: pathlib.Path, enabled: bool) -> str:
    if not enabled:
        return ""
    sw, sh = probe_video_dims(src)
    if sw > 0 and sh > 0 and min(sw, sh) < 1080:
        return f",{UPSCALE_SHARPEN_VF}"
    return ""


def _warn_fast_female_if_needed(seg: dict, sid: str, speed: float):
    if seg.get("female_voice", False) and speed > 1.05 and not seg.get("allow_fast_female", False):
        print(
            f"  ⚠️ [女声变速告警] 段 {sid} 设 female_voice=True 且 speed={speed:.2f}x > 1.05x，"
            f"女声单独加速 >1.05x 易放大刺耳毛刺（建议 ≤1.05x、开启 voice_deharsh，或显式设 allow_fast_female=True）"
        )


def probe_dur(p: pathlib.Path) -> float:
    r = subprocess.run([FFMPEG, "-i", str(p)], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", r.stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def detect_speech_end(p: pathlib.Path) -> float:
    dur = probe_dur(p)
    r = subprocess.run([FFMPEG, "-i", str(p), "-af", "silencedetect=noise=-35dB:d=0.15", "-f", "null", "-"],
                       capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", r.stderr)]
    if starts and (not ends or len(starts) > len(ends) or abs(ends[-1] - dur) < 0.15):
        return min(dur, starts[-1])
    return dur


def _prep_endcard_hold(src: pathlib.Path, seg: dict, out_p: pathlib.Path) -> float:
    """Skip any leading black/muddy fade-in frames in endcard clip and hold the clean bright card steadily."""
    hold_dur = float(seg.get("duration", 2.65))
    luma_th = float(seg.get("luma_threshold", 220.0))
    skip_black = bool(seg.get("skip_leading_black", True))

    cap = cv2.VideoCapture(str(src))
    clean_frame = None
    last_frame = None
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        last_frame = fr
        if skip_black and clean_frame is None and float(fr.mean()) >= luma_th:
            clean_frame = fr.copy()
    cap.release()
    best = clean_frame if clean_frame is not None else last_frame
    if best is None:
        raise RuntimeError(f"Empty endcard video: {src}")
    if best.shape[1] != W or best.shape[0] != H:
        best = cv2.resize(best, (W, H), interpolation=cv2.INTER_LANCZOS4)

    n_hold = max(1, int(round(hold_dur * FPS)))
    tmp_png = out_p.with_suffix(".clean.png")
    cv2.imwrite(str(tmp_png), best)
    exact_d = n_hold / float(FPS)
    subprocess.check_call([
        FFMPEG, "-y", "-loop", "1", "-i", str(tmp_png), "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-t", f"{exact_d:.3f}",
        "-vf", f"scale={W}:{H},fps={FPS},format=yuv420p",
        "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-c:a", "pcm_s16le",
        "-shortest", str(out_p)
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return probe_dur(out_p)


def prep_segment(
    seg: dict,
    work_dir: pathlib.Path,
    spec_deharsh: bool | float = False,
    spec_upscale_sharpen: bool = False,
) -> tuple[pathlib.Path, float]:
    """Prepare one normalized 1080x1920 24fps PCM segment according to its kind."""
    sid = seg["id"]
    kind = seg["kind"]  # "vo" | "lipsync" | "vo_concat" | "frosted_24fps" | "optical_flow_vo" | "raw"
    out_p = work_dir / f"seg_{sid}.mp4"
    grade = seg.get("grade_filter", GRADE_MACRO if seg.get("grade") == "macro" else GRADE_COOL)
    deharsh_strength = _resolve_deharsh_strength(seg.get("voice_deharsh", spec_deharsh))
    use_upscale_sharpen = bool(seg.get("upscale_sharpen", spec_upscale_sharpen))

    if kind == "raw":
        src = pathlib.Path(seg["video"])
        if seg.get("endcard_hold") or seg.get("skip_leading_black"):
            d = _prep_endcard_hold(src, seg, out_p)
            return out_p, d
        dur = float(seg.get("duration", probe_dur(src)))
        sharpen_vf = _upscale_sharpen_filter(src, use_upscale_sharpen)
        subprocess.check_call([
            FFMPEG, "-y", "-i", str(src), "-t", f"{dur:.3f}",
            "-vf", f"scale={W}:{H}:flags=lanczos:force_original_aspect_ratio=increase,crop={W}:{H}{sharpen_vf},fps={FPS},format=yuv420p",
            "-af", f"apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo",
            "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-c:a", "pcm_s16le", str(out_p)
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_p, probe_dur(out_p)

    if kind == "lipsync":
        src = pathlib.Path(seg["video"])
        speed = float(seg.get("speed", 1.10))
        _warn_fast_female_if_needed(seg, sid, speed)
        tail = float(seg.get("tail", 0.14))
        sp_end = detect_speech_end(src)
        cut_end = min(probe_dur(src), sp_end + tail)
        new_d = float(seg.get("max_dur", cut_end / speed))
        new_d = min(new_d, cut_end / speed)
        af_extra = seg.get("af_extra", "highpass=f=75,equalizer=f=2400:t=q:w=1.5:g=-1.2,alimiter=limit=0.92")
        af_chain = f"atempo={speed:.4f},{af_extra}," if abs(speed - 1.0) > 0.001 else f"{af_extra},"
        vf_pts = f"setpts=PTS/{speed:.4f}," if abs(speed - 1.0) > 0.001 else ""
        sharpen_vf = _upscale_sharpen_filter(src, use_upscale_sharpen)
        if deharsh_strength > 0.0:
            tmp_a = work_dir / f"seg_{sid}_lip_a.wav"
            tmp_a_dh = work_dir / f"seg_{sid}_lip_a_deharsh.wav"
            subprocess.check_call([
                FFMPEG, "-y", "-i", str(src), "-t", f"{new_d:.3f}", "-vn",
                "-af", f"{af_chain}apad=whole_dur={new_d:.3f},atrim=0:{new_d:.3f},"
                       f"aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo",
                "-c:a", "pcm_s16le", str(tmp_a)
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deharsh_wav_file(tmp_a, tmp_a_dh, strength=deharsh_strength)
            subprocess.check_call([
                FFMPEG, "-y", "-i", str(src), "-i", str(tmp_a_dh), "-t", f"{new_d:.3f}",
                "-vf", f"scale={W}:{H}:flags=lanczos:force_original_aspect_ratio=increase,crop={W}:{H}{sharpen_vf},{vf_pts}fps={FPS},{grade},format=yuv420p",
                "-af", f"apad=whole_dur={new_d:.3f},atrim=0:{new_d:.3f},afade=t=in:st=0:d=0.01,"
                       f"afade=t=out:st={max(0.02, new_d-0.015):.3f}:d=0.015,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo",
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-c:a", "pcm_s16le", str(out_p)
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.check_call([
                FFMPEG, "-y", "-i", str(src), "-t", f"{new_d:.3f}",
                "-vf", f"scale={W}:{H}:flags=lanczos:force_original_aspect_ratio=increase,crop={W}:{H}{sharpen_vf},{vf_pts}fps={FPS},{grade},format=yuv420p",
                "-af", f"{af_chain}apad=whole_dur={new_d:.3f},atrim=0:{new_d:.3f},afade=t=in:st=0:d=0.01,"
                       f"afade=t=out:st={max(0.02, new_d-0.015):.3f}:d=0.015,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo",
                "-map", "0:v:0", "-map", "0:a:0",
                "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-c:a", "pcm_s16le", str(out_p)
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_p, probe_dur(out_p)

    # VO-based segments: first pace audio (pitch-preserving atempo only — never asetrate!)
    a_src = pathlib.Path(seg["audio"])
    a_speed = float(seg.get("speed", 1.08))
    _warn_fast_female_if_needed(seg, sid, a_speed)
    tail = float(seg.get("tail", 0.08))
    tmp_a = work_dir / f"seg_{sid}_a.wav"
    af_vo = f"highpass=f=75,atempo={a_speed:.4f},alimiter=limit=0.92" if abs(a_speed - 1.0) > 0.001 else "highpass=f=75,alimiter=limit=0.92"
    subprocess.check_call([
        FFMPEG, "-y", "-i", str(a_src), "-af", af_vo,
        "-ar", "44100", "-ac", "2", str(tmp_a)
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if deharsh_strength > 0.0:
        tmp_a_dh = work_dir / f"seg_{sid}_a_deharsh.wav"
        deharsh_wav_file(tmp_a, tmp_a_dh, strength=deharsh_strength)
        tmp_a = tmp_a_dh
    target = float(seg.get("max_dur", probe_dur(tmp_a) + tail))
    target = min(target, probe_dur(tmp_a) + tail)

    if kind == "frosted_24fps":
        bg_v = work_dir / f"seg_{sid}_bg.mp4"
        make_frosted_24fps_bg(pathlib.Path(seg["video"]), target + 0.15, bg_v, W, H, FPS)
        subprocess.check_call([
            FFMPEG, "-y", "-i", str(bg_v), "-i", str(tmp_a), "-t", f"{target:.3f}",
            "-af", f"apad=whole_dur={target:.3f},atrim=0:{target:.3f},afade=t=in:st=0:d=0.01,"
                   f"afade=t=out:st={max(0.02, target-0.015):.3f}:d=0.015,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo",
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "pcm_s16le", str(out_p)
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_p, probe_dur(out_p)

    if kind == "optical_flow_vo":
        v_src = pathlib.Path(seg["video"])
        v_dur = probe_dur(v_src)
        sp_v = v_dur / target if v_dur < target else 1.0
        sharpen_vf = _upscale_sharpen_filter(v_src, use_upscale_sharpen)
        vf = (f"scale={W}:{H}:flags=lanczos:force_original_aspect_ratio=increase,crop={W}:{H}{sharpen_vf},"
              f"setpts=PTS/{sp_v:.4f},minterpolate=fps={FPS}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
              f"{grade},format=yuv420p")
        subprocess.check_call([
            FFMPEG, "-y", "-i", str(v_src), "-i", str(tmp_a), "-t", f"{target:.3f}",
            "-vf", vf,
            "-af", f"apad=whole_dur={target:.3f},atrim=0:{target:.3f},afade=t=in:st=0:d=0.01,"
                   f"afade=t=out:st={max(0.02, target-0.015):.3f}:d=0.015,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-c:a", "pcm_s16le", str(out_p)
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_p, probe_dur(out_p)

    if kind == "vo_concat":
        vids = seg["videos"]
        ratios = seg.get("ratios", [1.0 / len(vids)] * len(vids))
        zoom_outs = seg.get("zoom_outs", [0.0] * len(vids))
        parts = []
        for idx, (vp, rat, z_out) in enumerate(zip(vids, ratios, zoom_outs)):
            pd = round(target * float(rat), 3)
            pp = work_dir / f"seg_{sid}_p{idx}.mp4"
            sharpen_vf = _upscale_sharpen_filter(pathlib.Path(vp), use_upscale_sharpen)
            if float(z_out) > 0.005:
                z0 = 1.0 + float(z_out)
                n_fr = max(2, int(round(pd * FPS)))
                sw, sh = int(round(W * z0)), int(round(H * z0))
                vf = (f"scale={sw}:{sh}:flags=lanczos:force_original_aspect_ratio=increase,crop={sw}:{sh}{sharpen_vf},"
                      f"zoompan=z='{z0:.4f}-{float(z_out):.4f}*on/{n_fr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                      f"d=1:s={W}x{H}:fps={FPS},{grade},format=yuv420p")
            else:
                vf = f"scale={W}:{H}:flags=lanczos:force_original_aspect_ratio=increase,crop={W}:{H}{sharpen_vf},fps={FPS},{grade},format=yuv420p"
            subprocess.check_call([
                FFMPEG, "-y", "-i", str(vp), "-t", f"{pd:.3f}",
                "-vf", vf, "-an", "-c:v", "libx264", "-crf", "16", "-preset", "medium", str(pp)
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            parts.append(pp)
        lst = work_dir / f"seg_{sid}_list.txt"
        lst.write_text("\n".join(f"file '{p}'" for p in parts) + "\n", encoding="utf-8")
        subprocess.check_call([
            FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(tmp_a), "-t", f"{target:.3f}",
            "-af", f"apad=whole_dur={target:.3f},atrim=0:{target:.3f},afade=t=in:st=0:d=0.01,"
                   f"afade=t=out:st={max(0.02, target-0.015):.3f}:d=0.015,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo",
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "pcm_s16le", str(out_p)
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_p, probe_dur(out_p)

    # Default "vo"
    v_src = pathlib.Path(seg["video"])
    v_dur = probe_dur(v_src)
    sp_v = v_dur / target if v_dur < target else 1.0
    pts = f"setpts=PTS/{sp_v:.4f}," if sp_v < 0.995 else ""
    sharpen_vf = _upscale_sharpen_filter(v_src, use_upscale_sharpen)
    subprocess.check_call([
        FFMPEG, "-y", "-i", str(v_src), "-i", str(tmp_a), "-t", f"{target:.3f}",
        "-vf", f"scale={W}:{H}:flags=lanczos:force_original_aspect_ratio=increase,crop={W}:{H}{sharpen_vf},{pts}fps={FPS},{grade},format=yuv420p",
        "-af", f"apad=whole_dur={target:.3f},atrim=0:{target:.3f},afade=t=in:st=0:d=0.01,"
               f"afade=t=out:st={max(0.02, target-0.015):.3f}:d=0.015,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo",
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-c:a", "pcm_s16le", str(out_p)
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out_p, probe_dur(out_p)


def load_static_rgba(path_str: str | None) -> np.ndarray | None:
    if not path_str:
        return None
    p = pathlib.Path(path_str)
    if not p.exists():
        return None
    img = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.shape[0] != H or img.shape[1] != W:
        img = cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)
    return img  # BGRA


def overlay_bgra(frame_bgr: np.ndarray, bgra: np.ndarray) -> np.ndarray:
    a = bgra[:, :, 3]
    if not np.any(a):
        return frame_bgr
    ys, xs = np.nonzero(a)
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    sub = bgra[y0:y1, x0:x1]
    al = sub[:, :, 3:4].astype(np.float32) / 255.0
    out = frame_bgr.copy()
    out[y0:y1, x0:x1] = np.clip(sub[:, :, :3].astype(np.float32) * al + frame_bgr[y0:y1, x0:x1].astype(np.float32) * (1.0 - al), 0, 255).astype(np.uint8)
    return out


def _resolve_span(item: dict, t_map: dict[str, tuple[float, float]]) -> tuple[float, float]:
    if "start" in item and "end" in item:
        return float(item["start"]), float(item["end"])
    if "seg" in item and item["seg"] in t_map:
        st, ed = t_map[item["seg"]]
        return st + float(item.get("start_off", 0.0)), ed + float(item.get("end_off", 0.0))
    return 0.0, 0.0


def _resolve_jump_cuts(spec: dict, t_map: dict[str, tuple[float, float]]) -> list[dict]:
    out = []
    for jc in spec.get("jump_cuts", []):
        if "seg" in jc and jc["seg"] in t_map:
            seg_st, seg_ed = t_map[jc["seg"]]
            if "pattern" in jc:
                # Rhythmic alternating 100% / scale pattern inside segment!
                step = float(jc["pattern"].get("step_s", 2.35))
                sc_alt = float(jc["pattern"].get("alt_scale", 1.12))
                anc = jc["pattern"].get("anchor", [540, 620])
                cur = seg_st
                idx = 0
                while cur < seg_ed:
                    nxt = min(seg_ed, cur + step)
                    out.append({"start": cur, "end": nxt, "scale": 1.0 if idx % 2 == 0 else sc_alt, "anchor": anc})
                    cur = nxt
                    idx += 1
            elif "smooth_zoom" in jc:
                # Continuous imperceptible Ken Burns push-in across entire segment (zero abrupt mid-sentence jumps!)
                sz = jc["smooth_zoom"]
                s0 = float(sz.get("from", 1.0))
                s1 = float(sz.get("to", 1.06))
                anc = sz.get("anchor", [540, 620])
                out.append({
                    "start": seg_st, "end": seg_ed, "linear": True,
                    "keyframes": [[seg_st, s0, float(anc[0]), float(anc[1])], [seg_ed, s1, float(anc[0]), float(anc[1])]]
                })
            elif "keyframes_rel" in jc:
                kfs = [[seg_st + float(k[0]), float(k[1]), float(k[2]), float(k[3])] for k in jc["keyframes_rel"]]
                out.append({"start": seg_st, "end": seg_ed, "linear": bool(jc.get("linear", False)), "keyframes": kfs})
            else:
                st, ed = _resolve_span(jc, t_map)
                out.append({"start": st, "end": ed, "scale": jc.get("scale", 1.0), "anchor": jc.get("anchor", [540, 620])})
        else:
            out.append(jc)
    return out


def render_from_spec(spec_path: pathlib.Path, out_mp4: pathlib.Path, qc_sheet: pathlib.Path | None = None):
    raw_spec = spec_path.read_bytes()
    spec = json.loads(raw_spec)
    mode = spec.get("mode", "A")
    global_beauty = str(spec.get("skin_beauty", "off"))
    global_light_glue = str(spec.get("light_glue", "off"))
    global_deharsh = spec.get("voice_deharsh", False)
    global_upscale_sharpen = bool(spec.get("upscale_sharpen", False))
    caption_style = str(spec.get("caption_style", ""))
    caption_y = float(spec.get("caption_y", 1480.0 if caption_style == "outline_clean" else 1595.0))

    work_dir = out_mp4.parent / f"_work_{out_mp4.stem}"
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Prep all segments & exact timeline map
    seg_files = []
    t_map: dict[str, tuple[float, float]] = {}
    seg_beauty_map: list[tuple[float, float, str, bool]] = []
    t_cur = 0.0
    print(
        f"=== Preparing segments (skin_beauty={global_beauty}, "
        f"voice_deharsh={global_deharsh}, upscale_sharpen={global_upscale_sharpen}) ==="
    )
    for seg in spec["segments"]:
        p, d = prep_segment(
            seg,
            work_dir,
            spec_deharsh=global_deharsh,
            spec_upscale_sharpen=global_upscale_sharpen,
        )
        seg_files.append((seg, p, d))
        t_map[seg["id"]] = (t_cur, t_cur + d)
        is_macro = (seg.get("grade") == "macro") or (seg.get("kind") in ("raw", "frosted_24fps"))
        seg_lvl = str(seg.get("skin_beauty", global_beauty)) if seg.get("beauty", False) else "off"
        if is_macro:
            seg_lvl = "off"
        seg_beauty_map.append((t_cur, t_cur + d, seg_lvl, is_macro))
        print(f"  [{seg['id']:5s}] {t_cur:6.2f}s -> {t_cur + d:6.2f}s ({d:.2f}s) | beauty={seg_lvl}")
        t_cur += d
    total_dur = t_cur
    preflight = check_spec(spec, t_map)
    if not preflight["passed"]:
        preflight.update(delivery="preview", feedback_checked=False, media_checked=False, spec_supplied=True, timeline=t_map)
        out_mp4.with_suffix(".preflight.json").write_text(
            json.dumps(preflight, ensure_ascii=False, indent=2), encoding="utf-8")
        print("QC FAIL · 未合成", *preflight["spec_errors"], *preflight["price_warnings"], sep="\n")
        return preflight

    # 2. Concat clean PCM dialogue track (keeps 0-frame exact lip-sync!)
    lst = work_dir / "concat_list.txt"
    lst.write_text("\n".join(f"file '{p}'" for _, p, _ in seg_files) + "\n", encoding="utf-8")
    dlg_wav = work_dir / "dialogue.wav"
    base_mp4 = work_dir / "base_concat.mp4"
    subprocess.check_call([
        FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
        "-c:v", "copy", "-c:a", "pcm_s16le", str(base_mp4)
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.check_call([
        FFMPEG, "-y", "-i", str(base_mp4), "-vn", "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2", str(dlg_wav)
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # 3. Mix peak-aligned real SFX + strong sidechain-ducked beat BGM -> -14.0 LUFS
    mix_wav = work_dir / "master_audio.wav"
    amix = spec.get("audio_mix", {})
    sfx_cues = []
    for cue in spec.get("sfx_cues", []):
        c = dict(cue)
        if "t" not in c and "seg" in c and c["seg"] in t_map:
            c["t"] = t_map[c["seg"]][0] + float(c.get("off", 0.0))
        if "t" in c:
            sfx_cues.append(c)
    mix_master_audio(
        dlg_wav, total_dur, mix_wav,
        bgm_key=spec.get("bgm", mode),
        bgm_vol=float(amix.get("bgm_vol", spec.get("bgm_vol", 0.16 if mode == "A" else 0.19))),
        sfx_cues=sfx_cues,
        sidechain_threshold=float(amix.get("sidechain_threshold", 0.025)),
        sidechain_ratio=float(amix.get("sidechain_ratio", 6.0)),
        sidechain_attack=float(amix.get("sidechain_attack", 15.0)),
        sidechain_release=float(amix.get("sidechain_release", 190.0)),
    )

    # 4. Compute exact frame count & metadata without loading entire video into RAM (prevents excessive swap!)
    cap_meta = cv2.VideoCapture(str(base_mp4))
    n_frames = int(cap_meta.get(cv2.CAP_PROP_FRAME_COUNT))
    cap_meta.release()
    if n_frames <= 0:
        cap_cnt = cv2.VideoCapture(str(base_mp4))
        n_frames = 0
        while cap_cnt.grab():
            n_frames += 1
        cap_cnt.release()
    total_dur = n_frames / float(FPS)

    # Resolve static overlays (supports auto_last_sec relative to last non-END segment!)
    non_end_segs = [s["id"] for s, _, _ in seg_files if s.get("kind") != "raw"]
    content_end_t = t_map[non_end_segs[-1]][1] if non_end_segs else total_dur
    static_layers = []
    for ov in spec.get("static_overlays", []):
        img = load_static_rgba(ov["path"])
        if img is None:
            continue
        if "auto_last_sec" in ov:
            ed = content_end_t
            st = max(0.0, ed - float(ov["auto_last_sec"]))
        elif "until_content_end" in ov and ov["until_content_end"]:
            st = float(ov.get("start", 0.0))
            ed = content_end_t
        else:
            st, ed = _resolve_span(ov, t_map)
        static_layers.append((img, st, ed))

    # Build resolved transitions (default: pure hard cut!)
    trans_windows = []
    for tr in spec.get("transitions", []):
        cut_t = t_map[tr["at_seg"]][0]
        half = float(tr.get("dur", 0.24)) * 0.5
        trans_windows.append((cut_t - half, cut_t + half, cut_t, tr.get("style", "crossfade")))

    # Optional clean endcard crossfade (bright frame -> bright endcard, zero black!)
    end_seg_entry = next((s for s, _, _ in seg_files if s.get("kind") == "raw" and s.get("fade_in_dur")), None)
    end_fade_dur = float(end_seg_entry.get("fade_in_dur", 0.0)) if end_seg_entry else 0.0
    end_start_t = t_map[end_seg_entry["id"]][0] if end_seg_entry else -1.0

    # Resolve jump cuts, price screens, trust cards, tags, magnifiers, oval callouts, caption suppress ranges
    jump_cuts = _resolve_jump_cuts(spec, t_map)
    price_screens = [(_resolve_span(p, t_map), p) for p in spec.get("static_price_screens", [])]
    trust_cards = [(_resolve_span(tc, t_map), tc) for tc in spec.get("centered_trust_cards", [])]
    frosted_tags = [(_resolve_span(ft, t_map), ft) for ft in spec.get("frosted_tags", [])]
    oval_callouts = [(_resolve_span(oc, t_map), oc) for oc in spec.get("oval_callouts", [])]
    sup_ranges = [_resolve_span(r, t_map) for r in spec.get("caption_suppress_ranges", [])]

    # Targeted low-RAM pre-reads: ONLY transition anchor frames & magnifier tracking ROI segments
    trans_anchor_frames: dict[int, np.ndarray] = {}
    if trans_windows:
        need_idxs = set()
        for _, _, cut_t, _ in trans_windows:
            need_idxs.add(max(0, min(n_frames - 1, int(round((cut_t - 1.0 / FPS) * FPS)))))
            need_idxs.add(max(0, min(n_frames - 1, int(round((cut_t + 1.0 / FPS) * FPS)))))
        cap_tr = cv2.VideoCapture(str(base_mp4))
        for ni in sorted(need_idxs):
            cap_tr.set(cv2.CAP_PROP_POS_FRAMES, ni)
            ok, fr = cap_tr.read()
            if ok:
                trans_anchor_frames[ni] = fr
        cap_tr.release()

    mag_entries = []
    for mag in spec.get("tracked_magnifiers", []):
        st, ed = _resolve_span(mag, t_map)
        fs = max(0, int(round(st * FPS)))
        fe = min(n_frames - 1, int(round(ed * FPS)))
        cap_m = cv2.VideoCapture(str(base_mp4))
        cap_m.set(cv2.CAP_PROP_POS_FRAMES, fs)
        sub_frames = {}
        for fi_m in range(fs, fe + 1):
            ok, fr = cap_m.read()
            if not ok:
                break
            sub_frames[fi_m] = fr
        cap_m.release()
        # Run tracker on dense shifted slice and remap indices back
        ordered = [sub_frames[k] for k in sorted(sub_frames.keys())]
        raw_tracks = track_red_marker_frames(ordered, 0, len(ordered) - 1, FPS, mag)
        tracks = {fs + k: v for k, v in raw_tracks.items()}
        del sub_frames, ordered
        mag_entries.append((st, ed, mag, tracks))

    legacy_price_cfg = spec.get("animated_price_card")
    pc_st, pc_ed = t_map[legacy_price_cfg["seg"]] if legacy_price_cfg else (-1.0, -1.0)

    # 5. Stream frame-by-frame compositing directly into FFmpeg (<200MB RAM peak!)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    ff_proc = subprocess.Popen([
        FFMPEG, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-i", str(mix_wav),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-profile:v", "high", "-level", "4.1", "-crf", "18", "-preset", "medium",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
        "-shortest", str(out_mp4)
    ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    surf = skia.Surface(W, H)
    cam_fx = spec.get("camera_fx", [])
    captions = spec.get("captions", [])
    stickers = spec.get("stickers", [])
    end_fade_src_frame = None
    end_start_fi = int(round(end_start_t * FPS)) if end_fade_dur > 0.0 else -1

    cap_stream = cv2.VideoCapture(str(base_mp4))
    fi = 0
    while True:
        ok, frame = cap_stream.read()
        if not ok:
            break
        t = fi / float(FPS)

        # 0. Apply skin_beauty ONLY to portrait frames marked beauty=true, + 20% post light_glue (never on END raw card!)
        cur_is_macro = False
        cur_is_raw = False
        for st_b, ed_b, lvl, is_macro in seg_beauty_map:
            if st_b <= t < ed_b:
                cur_is_macro = is_macro
                cur_is_raw = (t >= content_end_t - 0.01)
                if lvl != "off" and not is_macro:
                    frame = apply_skin_beauty(frame, lvl, is_macro=False)
                break
        if global_light_glue != "off" and not cur_is_raw:
            frame = apply_light_glue(frame, level=global_light_glue, frame_idx=fi, is_macro=cur_is_macro)

        # A. Rhythmic jump cuts / push-ins (before overlays so graphics stay razor sharp!)
        frame = apply_jump_cuts(frame, t, jump_cuts)
        if end_start_fi > 0 and fi == end_start_fi - 1:
            end_fade_src_frame = frame.copy()

        # B. Restrained transitions (only those explicitly declared in JSON)
        in_trans = False
        for tw_st, tw_ed, cut_t, style in trans_windows:
            if tw_st <= t <= tw_ed:
                p = clamp((t - tw_st) / max(tw_ed - tw_st, 1e-4))
                idx_a = max(0, min(n_frames - 1, int(round((cut_t - 1.0 / FPS) * FPS))))
                idx_b = max(0, min(n_frames - 1, int(round((cut_t + 1.0 / FPS) * FPS))))
                fa = frame if t < cut_t else trans_anchor_frames.get(idx_a, frame)
                fb = trans_anchor_frames.get(idx_b, frame) if t < cut_t else frame
                if style == "bands_h":
                    fa_rgb = cv2.cvtColor(fa, cv2.COLOR_BGR2RGB)
                    fb_rgb = cv2.cvtColor(fb, cv2.COLOR_BGR2RGB)
                    out_rgb = cinetic_fx.bands(fa_rgb, fb_rgb, p, cuts=[480, 960, 1440], order=[0.0, 0.30, 0.12, 0.45], lag=0.35, direction=-1, axis="x", blur=18)
                    frame = cv2.cvtColor(out_rgb, cv2.COLOR_RGB2BGR)
                elif style == "bands_v":
                    fa_rgb = cv2.cvtColor(fa, cv2.COLOR_BGR2RGB)
                    fb_rgb = cv2.cvtColor(fb, cv2.COLOR_BGR2RGB)
                    out_rgb = cinetic_fx.bands(fa_rgb, fb_rgb, p, cuts=[270, 540, 810], order=[0.05, 0.35, 0.0, 0.25], lag=0.32, direction=-1, axis="y", blur=18)
                    frame = cv2.cvtColor(out_rgb, cv2.COLOR_RGB2BGR)
                else:
                    frame = blend_transition(fa, fb, p, style=style)
                in_trans = True
                break

        # C. Bright zero-black crossfade entering endcard (optional)
        if end_fade_dur > 0.0 and end_start_t <= t < end_start_t + end_fade_dur:
            src_prev = end_fade_src_frame if end_fade_src_frame is not None else frame
            p = ease_out_cubic(clamp((t - end_start_t) / end_fade_dur))
            frame = cv2.addWeighted(src_prev, 1.0 - p, frame, p, 0)

        # D. Optional camera micro-shake / zoom punch / flash
        frame = apply_camera_fx(frame, t, cam_fx)

        # E. Standardized conversion visual modules
        for (st, ed), psc in price_screens:
            if st <= t <= ed and not in_trans:
                frame = draw_static_price_screens(frame, t - st, ed - st, psc)

        for (st, ed), tc in trust_cards:
            if st <= t <= ed and not in_trans:
                frame = draw_centered_trust_card(frame, t - st, ed - st, tc)

        for st, ed, mag, tracks in mag_entries:
            if st <= t <= ed:
                p_in = ease_out_cubic(clamp((t - st) / 0.20)) * clamp((ed - t) / 0.14)
                sxy = tracks.get(fi, (int(mag["prior_keyframes"][0][1]), int(mag["prior_keyframes"][0][2])))
                dxy = (int(mag["dst_xy"][0]), int(mag["dst_xy"][1]))
                frame = draw_tracked_magnifier(frame, sxy, dxy,
                                               radius=int(mag.get("radius", 215)),
                                               zoom=float(mag.get("zoom", 1.48)),
                                               p_in=p_in,
                                               offset_y=float(mag.get("offset_y", -22.0)))

        for (st, ed), oc in oval_callouts:
            if st <= t <= ed:
                frame = draw_oval_callout(frame, t - st, ed - st, oc)

        for (st, ed), ft in frosted_tags:
            if st <= t <= ed:
                frame = draw_frosted_tag(frame, t, ft, st, ed)

        # F. Skia dynamic canvas (legacy price card / stickers / subtitles)
        cap_suppressed = any(s <= t <= e for s, e in sup_ranges) or (t >= content_end_t - 0.02)
        with surf as canvas:
            canvas.clear(skia.ColorTRANSPARENT)
            if pc_st <= t <= pc_ed:
                draw_animated_price_card(canvas, t - pc_st, pc_ed - pc_st, mode=mode)
            for stk in stickers:
                draw_comic_sticker(canvas, t, stk)
            if not cap_suppressed:
                for c in captions:
                    draw_kinetic_caption(canvas, t, c, mode=mode, caption_style=caption_style, default_y=caption_y)
        frame = composite_skia_over_bgr(frame, surf)

        # G. Static compliance bar & brand logo (always on top!)
        for bgra, st, ed in static_layers:
            if st <= t <= ed:
                frame = overlay_bgra(frame, bgra)

        ff_proc.stdin.write(frame.tobytes())
        fi += 1

    cap_stream.release()
    ff_proc.stdin.close()
    rc = ff_proc.wait()
    if rc != 0:
        raise RuntimeError(f"FFmpeg encode failed with code {rc}")

    # 6. Automated QC Gate (full-layer banned scan + blackdetect + card overlap warnings + 16-frame sheet)
    rep = run_qc(out_mp4, spec=spec, sheet_out=qc_sheet, sample_times=spec.get("qc_times"), t_map=t_map)
    rep["timeline"] = {k: [round(v[0], 3), round(v[1], 3)] for k, v in t_map.items()}
    rep.update(delivery="preview", feedback_checked=False, sha256=file_hash(out_mp4),
               spec_sha256=hashlib.sha256(raw_spec).hexdigest(), timeline_sha256=timeline_hash(rep["timeline"]))
    rep_p = out_mp4.with_suffix(".qc.json")
    rep_p.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"\n{'✅ QC PASS' if rep['passed'] else '⚠️ QC FAIL'}: {out_mp4.name} | "
        f"{rep['duration_s']}s | {rep['size_mb']}MB | beauty={rep['skin_beauty']} | "
        f"LUFS={rep['loudness'].get('input_i')} | black={len(rep['black_segments'])} | "
        f"banned={len(rep['banned_hits'])} | cards={rep['card_count']} | "
        f"overlaps={len(rep['overlap_warnings'])}"
    )
    for w in rep["price_warnings"] + rep["price_errors"] + rep["banned_hits"] + rep["card_count_warnings"] + rep["overlap_warnings"]:
        print("  ⚠️", w)
    return rep


if __name__ == "__main__":
    ap = argparse.ArgumentParser(allow_abbrev=False, description="默认渲染预览。交片和结案复查已有 --out，不重新渲染")
    ap.add_argument("--spec", required=True, help="Timeline JSON spec path")
    ap.add_argument("--out", required=True, help="Output MP4 path")
    ap.add_argument("--sheet", default="", help="Optional QC contact sheet JPG path")
    add_delivery_options(ap)
    args = ap.parse_args()
    if args.final or args.close:
        if args.sheet:
            ap.error("--sheet 仅在渲染预览时生成")
        raise SystemExit(inspect_existing(args, pathlib.Path(args.out), pathlib.Path(args.spec)))
    print("仅预览 · 技术检查不代表允许交付")
    report = render_from_spec(pathlib.Path(args.spec), pathlib.Path(args.out), pathlib.Path(args.sheet) if args.sheet else None)

    raise SystemExit(0 if report["passed"] else 1)
