"""
真采样音效卡点与卡点 BGM 智能混音引擎（基于 Cinetic rhythm.py + 峰值起音对齐原则）：
- 自动检测本地 CC0/Mixkit 真采样 WAV 的真实峰值冲击点（attack_sec），
  将声音冲击瞬间精确对齐到视频切镜/抖动/弹贴纸那一帧（零延迟、零滞后！）
- BGM 自动侧链避让（人声说话时温柔压低、空隙回弹），输出广播级 -14.0 LUFS / -1.5 dBTP
"""
import pathlib
import subprocess
import numpy as np
from cinetic_bridge import AUDIO_LIB, FFMPEG, cinetic_rhythm

# Verified real Mixkit SFX aliases (ZERO synthetic sine/noise!)
SFX_ALIASES = {
    "pop":       AUDIO_LIB / "sfx/pop/pop_01_long_pop.wav",
    "pop_msg":   AUDIO_LIB / "sfx/pop/pop_02_message_pop_alert.wav",
    "pop_click": AUDIO_LIB / "sfx/pop/pop_03_hard_pop_click.wav",
    "comic_ok":  AUDIO_LIB / "sfx/comic/comic_01_correct_answer_tone.wav",
    "whoosh":    AUDIO_LIB / "sfx/whoosh_real/whoosh_real_02_cinematic_whoosh_fast_transi.wav",
    "whoosh_sm": AUDIO_LIB / "sfx/whoosh_real/whoosh_real_03_arrow_whoosh.wav",
    "impact":    AUDIO_LIB / "sfx/impact/impact_01_cinematic_whoosh_deep_impact.wav",
    "shutter":   AUDIO_LIB / "sfx/shutter/shutter_01_camera_shutter_click.wav",
}

BGM_ALIASES = {
    "A": AUDIO_LIB / "bgm/A_bright_clean_beat.wav",
    "B": AUDIO_LIB / "bgm/B_energetic_douyin_beat.wav",
}

_ATTACK_CACHE: dict[str, float] = {}


def detect_sfx_attack(wav_path: pathlib.Path) -> float:
    """Measure true acoustic peak time (seconds) inside a real sampled SFX WAV."""
    key = str(wav_path)
    if key in _ATTACK_CACHE:
        return _ATTACK_CACHE[key]
    raw = subprocess.check_output([
        FFMPEG, "-v", "error", "-i", str(wav_path), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"
    ])
    x = np.abs(np.frombuffer(raw, dtype=np.float32))
    if len(x) == 0:
        return 0.0
    # Smooth 20ms RMS envelope to locate true perceived impact peak
    win = 320
    env = np.convolve(x, np.ones(win) / win, mode="same")
    peak_idx = int(np.argmax(env))
    # Cap lead-in shift to <= 0.45s so long cinematic tails don't over-shift
    attack = min(0.45, peak_idx / 16000.0)
    _ATTACK_CACHE[key] = attack
    return attack


def analyze_bgm_beats(bgm_path: pathlib.Path, seconds: float = 65.0) -> dict:
    """Use Cinetic Studio rhythm.py (features/tempo/pulse) directly via ffmpeg decode (zero ffprobe dependency!)."""
    raw = subprocess.check_output([
        FFMPEG, "-v", "error", "-i", str(bgm_path), "-t", f"{seconds:.3f}",
        "-ac", "1", "-ar", "16000", "-f", "f32le", "-"
    ])
    x = np.frombuffer(raw, dtype=np.float32)
    flux, bass, energy = cinetic_rhythm.features(x)
    guesses = cinetic_rhythm.tempo(flux)
    bpm = float(guesses[0])
    period = 60.0 / max(bpm, 40.0)
    phase, second_score, _ = cinetic_rhythm.pulse(flux, bpm, details=True)
    beats = []
    t = float(phase)
    while t <= seconds:
        beats.append(round(t, 3))
        t += period
    return {"bpm": round(bpm, 2), "candidates": guesses, "period_s": round(period, 3), "phase_s": round(float(phase), 3), "beats": beats}


def mix_master_audio(dialogue_wav: pathlib.Path, total_dur: float, out_wav: pathlib.Path,
                     bgm_key: str = "A", bgm_vol: float = 0.14, sfx_cues: list[dict] | None = None,
                     sidechain_threshold: float = 0.035, sidechain_ratio: float = 4.0,
                     sidechain_attack: float = 20.0, sidechain_release: float = 200.0):
    """
    Mixes dialogue + beat BGM (with configurable sidechain ducking) + peak-aligned real Mixkit SFX -> -14.0 LUFS.
    Automatically pads dialogue with silence if total_dur exceeds dialogue length (e.g. extended 2.65s endcard hold).
    Each sfx_cue: {"alias": "pop"|"whoosh"|"impact"|"shutter"|"comic_ok", "t": float, "vol": float, "max_dur": float}
    """
    sfx_cues = sfx_cues or []
    bgm_path = BGM_ALIASES.get(bgm_key, pathlib.Path(bgm_key))
    cmd = [FFMPEG, "-y", "-i", str(dialogue_wav), "-i", str(bgm_path)]

    valid_cues = []
    for c in sfx_cues:
        p = SFX_ALIASES.get(c.get("alias", ""), pathlib.Path(c.get("file", "")))
        if p.exists():
            valid_cues.append((p, c))
            cmd += ["-i", str(p)]

    af = [
        f"[0:a]apad=whole_dur={total_dur:.3f},atrim=0:{total_dur:.3f},highpass=f=75,alimiter=limit=0.92,volume=1.08,asplit=2[dlg][dlg_sc]",
        f"[1:a]aloop=loop=-1:size=2e+09,atrim=0:{total_dur:.3f},"
        f"afade=t=in:st=0:d=0.30,afade=t=out:st={max(0.1, total_dur-1.2):.3f}:d=1.10,volume={bgm_vol:.3f}[bgm_raw]",
        f"[bgm_raw][dlg_sc]sidechaincompress=threshold={sidechain_threshold:.4f}:ratio={sidechain_ratio:.2f}:"
        f"attack={sidechain_attack:.1f}:release={sidechain_release:.1f}:makeup=1.0[bgm]",
    ]

    mix_inputs = "[dlg][bgm]"
    for idx, (p, c) in enumerate(valid_cues, start=2):
        target_t = float(c["t"])
        attack = detect_sfx_attack(p)
        # Align acoustic peak to exact visual hit frame!
        start_t = target_t - attack
        trim_in = max(0.0, -start_t)
        delay_ms = max(0, int(round(max(0.0, start_t) * 1000)))
        max_d = float(c.get("max_dur", 0.95))
        vol = float(c.get("vol", 0.30))
        af.append(
            f"[{idx}:a]atrim=start={trim_in:.3f}:duration={max_d:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=0.015,afade=t=out:st={max(0.05, max_d-0.18):.3f}:d=0.18,"
            f"adelay={delay_ms}|{delay_ms},volume={vol:.3f}[sx{idx}]"
        )
        mix_inputs += f"[sx{idx}]"

    af.append(f"{mix_inputs}amix=inputs={2+len(valid_cues)}:duration=first:dropout_transition=0:normalize=0[rawmix]")
    af.append("[rawmix]loudnorm=I=-14.0:TP=-1.5:LRA=8[outa]")

    cmd += ["-filter_complex", ";".join(af), "-map", "[outa]", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav)]
    subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
