"""
女声窄带动态共振抑制去刺耳模块（voice_deharsh.py · v2.3）
参考 Soothe2 思路：
- STFT（2048 点 Hann 窗、75% 重叠）在 1.0–3.9 kHz 频段计算每帧局部平滑频谱包络（中值 + 轻平滑）
- 当窄带尖峰超出局部包络阈值（> 4.5 dB）时，按柔膝动态增益曲线柔和压制超出部分（默认最多压制 ~7.5 dB，
  并在时间轴采用快启慢释平滑防音乐伪影，在频率轴轻度平滑防相位振铃）
- 配合轻微短时 RMS 动态压平，专治 TTS 女声连押四声硬字（如“价/下/档”在 1280–1810 Hz 聚集能量）的刺耳挤字感
- 立体声联动增益保像场、零 NaN、防削波（<= 0.95）
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import wave
import numpy as np
from scipy import ndimage, signal

try:
    from cinetic_bridge import FFMPEG
except Exception:
    _ff_dir = os.environ.get("FFMPEG_DIR", "")
    FFMPEG = f"{_ff_dir}/ffmpeg" if _ff_dir else (shutil.which("ffmpeg") or "ffmpeg")

BAND_LO_HZ = 1000.0
BAND_HI_HZ = 3900.0
DEFAULT_THRESH_DB = 4.5
DEFAULT_MAX_ATTEN_DB = 7.5


def _probe_audio_meta(path: pathlib.Path) -> tuple[int, int]:
    """Read WAV sample rate and channel count quickly, falling back to FFmpeg probe."""
    try:
        with wave.open(str(path), "rb") as wf:
            sr = int(wf.getframerate())
            ch = int(wf.getnchannels())
            if sr > 0 and ch > 0:
                return sr, ch
    except Exception:
        pass
    r = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True)
    m_sr = re.search(r"(\d+)\s*Hz", r.stderr)
    sr = int(m_sr.group(1)) if m_sr else 44100
    ch = 1 if re.search(r"Hz,\s*mono", r.stderr) else 2
    return sr, ch


def _local_spectral_envelope_db(mag_db: np.ndarray, sr: int, nperseg: int) -> np.ndarray:
    """Estimate smooth local spectral envelope along frequency axis (ignores narrow resonances)."""
    df = sr / float(nperseg)
    med_k = max(11, int(round(380.0 / max(df, 1.0))) | 1)
    env = ndimage.median_filter(mag_db, size=(med_k, 1), mode="nearest")
    env = ndimage.uniform_filter1d(env, size=5, axis=0, mode="nearest")
    return env


def measure_band_peak_stats(
    audio: np.ndarray,
    sr: int = 44100,
    band_lo: float = BAND_LO_HZ,
    band_hi: float = BAND_HI_HZ,
) -> dict:
    """Measure narrowband peak excess above local spectral envelope in 1.0-3.9 kHz."""
    if audio.size == 0:
        return {
            "max_excess_db": 0.0,
            "p99_excess_db": 0.0,
            "peak_ratio_linear": 1.0,
            "max_peak_ratio_linear": 1.0,
        }
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    mono = np.nan_to_num(mono.astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    n_samples = len(mono)
    nperseg = min(2048, max(256, 1 << int(np.floor(np.log2(max(256, n_samples))))))
    noverlap = int(nperseg * 0.75)

    freqs, _, zxx = signal.stft(
        mono, fs=sr, window="hann", nperseg=nperseg, noverlap=noverlap, boundary="zeros", padded=True
    )
    mag = np.abs(zxx)
    mag_db = 20.0 * np.log10(np.maximum(mag, 1e-8))
    env_db = _local_spectral_envelope_db(mag_db, sr, nperseg)

    band_mask = (freqs >= band_lo) & (freqs <= band_hi)
    if not np.any(band_mask):
        return {
            "max_excess_db": 0.0,
            "p99_excess_db": 0.0,
            "peak_ratio_linear": 1.0,
            "max_peak_ratio_linear": 1.0,
        }

    frame_rms = np.sqrt(np.mean(mag ** 2, axis=0) + 1e-16)
    frame_rms_db = 20.0 * np.log10(np.maximum(frame_rms, 1e-8))
    peak_frame_db = float(np.max(frame_rms_db)) if frame_rms_db.size else -120.0
    active = (frame_rms_db >= max(-55.0, peak_frame_db - 30.0))
    if not np.any(active):
        active = np.ones_like(frame_rms_db, dtype=bool)

    excess = np.maximum(0.0, mag_db[band_mask][:, active] - env_db[band_mask][:, active])
    max_ex = float(np.max(excess)) if excess.size else 0.0
    p99_ex = float(np.percentile(excess, 99.0)) if excess.size else 0.0
    return {
        "max_excess_db": max_ex,
        "p99_excess_db": p99_ex,
        "peak_ratio_linear": float(10.0 ** (p99_ex / 20.0)),
        "max_peak_ratio_linear": float(10.0 ** (max_ex / 20.0)),
    }


def _make_band_weight(freqs: np.ndarray, lo: float = BAND_LO_HZ, hi: float = BAND_HI_HZ) -> np.ndarray:
    """Cosine-tapered band weight covering [lo, hi] with gentle 100 Hz skirts."""
    w = np.zeros_like(freqs, dtype=np.float32)
    skirt_lo = max(0.0, lo - 100.0)
    skirt_hi = hi + 150.0
    in_core = (freqs >= lo) & (freqs <= hi)
    w[in_core] = 1.0
    ramp_up = (freqs >= skirt_lo) & (freqs < lo)
    if np.any(ramp_up):
        p = (freqs[ramp_up] - skirt_lo) / max(lo - skirt_lo, 1.0)
        w[ramp_up] = 0.5 * (1.0 - np.cos(np.pi * p))
    ramp_dn = (freqs > hi) & (freqs <= skirt_hi)
    if np.any(ramp_dn):
        p = (freqs[ramp_dn] - hi) / max(skirt_hi - hi, 1.0)
        w[ramp_dn] = 0.5 * (1.0 + np.cos(np.pi * p))
    return w


def deharsh_audio(
    audio: np.ndarray,
    sr: int = 44100,
    strength: float = 1.0,
    thresh_db: float = DEFAULT_THRESH_DB,
    max_atten_db: float = DEFAULT_MAX_ATTEN_DB,
) -> tuple[np.ndarray, dict]:
    """
    Apply dynamic 1.0-3.9 kHz narrowband resonance suppression + gentle syllable RMS softening.
    Accepts 1D (N,) or 2D (N, C) float32/float64 waveform in [-1, 1].
    """
    strength = float(max(0.0, strength))
    orig_ndim = audio.ndim
    x = np.nan_to_num(audio.astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    if x.ndim == 1:
        x = x[:, None]
    n_samples, n_ch = x.shape

    before_stats = measure_band_peak_stats(x, sr=sr)
    if n_samples == 0 or strength <= 1e-6:
        out = x[:, 0] if orig_ndim == 1 else x
        return out, {
            "before": before_stats,
            "after": before_stats,
        }

    # STFT setup: 2048-point Hann window, 75% overlap (clamped for tiny test clips)
    nperseg = 2048 if n_samples >= 2048 else max(256, 1 << int(np.floor(np.log2(max(256, n_samples)))))
    noverlap = int(nperseg * 0.75)

    zxx_list = []
    freqs = None
    for c in range(n_ch):
        freqs, _, zc = signal.stft(
            x[:, c], fs=sr, window="hann", nperseg=nperseg, noverlap=noverlap, boundary="zeros", padded=True
        )
        zxx_list.append(zc)

    # Linked stereo magnitude keeps stereo imaging rock-solid
    power_sum = np.zeros_like(np.abs(zxx_list[0]), dtype=np.float32)
    for zc in zxx_list:
        power_sum += (np.abs(zc).astype(np.float32) ** 2)
    mag = np.sqrt(power_sum / float(n_ch) + 1e-16)
    mag_db = 20.0 * np.log10(np.maximum(mag, 1e-8))
    env_db = _local_spectral_envelope_db(mag_db, sr, nperseg)

    band_w = _make_band_weight(freqs, BAND_LO_HZ, BAND_HI_HZ)[:, None]
    active_w = np.clip((mag_db - (-65.0)) / 10.0, 0.0, 1.0)
    over_db = np.maximum(0.0, mag_db - env_db - float(thresh_db)) * active_w * band_w

    # Soft-knee dynamic attenuation curve (6-8 dB max at strength=1.0)
    cap_db = min(14.0, float(max_atten_db) * strength)
    ratio = 0.78 * strength
    if cap_db > 1e-6:
        target_atten_db = cap_db * np.tanh((over_db * ratio) / cap_db)
    else:
        target_atten_db = np.zeros_like(over_db)

    # Light 3-bin frequency smoothing prevents ringing
    if target_atten_db.shape[0] >= 3:
        freq_smooth = target_atten_db.copy()
        freq_smooth[1:-1, :] = (
            0.20 * target_atten_db[:-2, :]
            + 0.60 * target_atten_db[1:-1, :]
            + 0.20 * target_atten_db[2:, :]
        )
        target_atten_db = freq_smooth

    # Temporal smoothing (fast ~12ms attack, smooth ~65ms release) prevents musical artifacts
    hop_s = (nperseg - noverlap) / float(sr)
    alpha_atk = float(1.0 - np.exp(-hop_s / 0.012))
    alpha_rel = float(1.0 - np.exp(-hop_s / 0.065))
    smoothed_atten_db = np.empty_like(target_atten_db)
    cur = target_atten_db[:, 0].copy()
    smoothed_atten_db[:, 0] = cur
    for t_idx in range(1, target_atten_db.shape[1]):
        nxt = target_atten_db[:, t_idx]
        alpha = np.where(nxt > cur, alpha_atk, alpha_rel)
        cur = cur + alpha * (nxt - cur)
        smoothed_atten_db[:, t_idx] = cur

    gain = (10.0 ** (-smoothed_atten_db / 20.0)).astype(np.float32)

    # Reconstruct time-domain channels via ISTFT
    y = np.zeros_like(x, dtype=np.float32)
    for c in range(n_ch):
        _, yc = signal.istft(
            zxx_list[c] * gain, fs=sr, window="hann", nperseg=nperseg, noverlap=noverlap, boundary=True
        )
        if len(yc) >= n_samples:
            y[:, c] = yc[:n_samples].astype(np.float32)
        else:
            y[:len(yc), c] = yc.astype(np.float32)

    # Gentle syllable-energy RMS peak softening (tames squeezed 4th-tone bursts without pumping)
    rms_win = max(16, int(round(0.025 * sr)))
    mono_sq = np.mean(y ** 2, axis=1)
    rms_env = np.sqrt(np.maximum(0.0, ndimage.uniform_filter1d(mono_sq, size=rms_win, mode="nearest")) + 1e-12)
    active_mask = rms_env > (10.0 ** (-42.0 / 20.0))
    if np.any(active_mask):
        ref_rms = float(np.percentile(rms_env[active_mask], 70.0))
        thresh_rms = max(ref_rms * 1.35, 1e-5)
        over_rms_db = np.maximum(0.0, 20.0 * np.log10((rms_env + 1e-8) / thresh_rms))
        max_rms_red = min(3.5, 2.2 * strength)
        if max_rms_red > 1e-6:
            rms_atten_db = max_rms_red * np.tanh((over_rms_db * 0.50) / max_rms_red)
            smooth_win = max(16, int(round(0.030 * sr)))
            rms_atten_db = ndimage.uniform_filter1d(rms_atten_db, size=smooth_win, mode="nearest")
            rms_gain = (10.0 ** (-rms_atten_db / 20.0)).astype(np.float32)
            y = y * rms_gain[:, None]

    # Final NaN guard + soft anti-clipping ceiling (<= 0.95)
    y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    if peak > 0.95:
        knee = 0.88
        sign = np.sign(y)
        ay = np.abs(y)
        over = ay > knee
        if np.any(over):
            headroom = 0.95 - knee
            ay[over] = knee + headroom * np.tanh((ay[over] - knee) / max(headroom, 1e-4))
        y = (sign * ay).astype(np.float32)
        new_peak = float(np.max(np.abs(y)))
        if new_peak > 0.95:
            y = (y * (0.95 / new_peak)).astype(np.float32)

    after_stats = measure_band_peak_stats(y, sr=sr)
    out = y[:, 0] if orig_ndim == 1 else y
    return out, {"before": before_stats, "after": after_stats}


def deharsh_wav_file(in_wav: pathlib.Path, out_wav: pathlib.Path, strength: float = 1.0) -> dict:
    """
    Read an audio/WAV file via FFmpeg, apply dynamic 1.0-3.9 kHz narrowband de-harshing,
    and write clean 16-bit PCM WAV to out_wav. Safe for in-place (in_wav == out_wav).
    Returns before/after 1.0-3.9 kHz peak ratio statistics.
    """
    in_wav = pathlib.Path(in_wav)
    out_wav = pathlib.Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    sr, ch = _probe_audio_meta(in_wav)
    raw = subprocess.check_output([
        FFMPEG, "-v", "error", "-i", str(in_wav),
        "-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(sr), "-ac", str(ch), "-"
    ])
    pcm = np.frombuffer(raw, dtype=np.float32).copy()
    if ch > 1:
        n_frames = len(pcm) // ch
        audio = pcm[: n_frames * ch].reshape(n_frames, ch)
    else:
        audio = pcm

    processed, info = deharsh_audio(audio, sr=sr, strength=strength)
    out_f32 = np.ascontiguousarray(processed, dtype=np.float32)

    tmp_out = out_wav.with_name(f".{out_wav.stem}.deharsh_tmp.wav")
    proc = subprocess.run(
        [
            FFMPEG, "-y", "-v", "error",
            "-f", "f32le", "-ar", str(sr), "-ac", str(ch), "-i", "-",
            "-c:a", "pcm_s16le", "-ar", str(sr), "-ac", str(ch), str(tmp_out),
        ],
        input=out_f32.tobytes(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        if tmp_out.exists():
            tmp_out.unlink()
        raise RuntimeError(f"FFmpeg encode failed in deharsh_wav_file: {proc.stderr.decode(errors='ignore')}")
    tmp_out.replace(out_wav)

    before = info["before"]
    after = info["after"]
    return {
        "input": str(in_wav),
        "output": str(out_wav),
        "sample_rate": sr,
        "channels": ch,
        "strength": float(strength),
        "band_hz": [BAND_LO_HZ, BAND_HI_HZ],
        "peak_excess_db_before": round(before["max_excess_db"], 2),
        "peak_excess_db_after": round(after["max_excess_db"], 2),
        "p99_excess_db_before": round(before["p99_excess_db"], 2),
        "p99_excess_db_after": round(after["p99_excess_db"], 2),
        "peak_ratio_before": round(before["peak_ratio_linear"], 3),
        "peak_ratio_after": round(after["peak_ratio_linear"], 3),
        "max_peak_ratio_before": round(before["max_peak_ratio_linear"], 3),
        "max_peak_ratio_after": round(after["max_peak_ratio_linear"], 3),
        "reduction_db": round(before["max_excess_db"] - after["max_excess_db"], 2),
        "p99_reduction_db": round(before["p99_excess_db"] - after["p99_excess_db"], 2),
        "max_abs_after": round(float(np.max(np.abs(out_f32))) if out_f32.size else 0.0, 4),
        "has_nan": bool(not np.all(np.isfinite(out_f32))),
    }
