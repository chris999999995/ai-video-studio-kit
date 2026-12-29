"""FFmpeg assembly, HyperFrames overlay rendering, and stem export."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from capeng.adapters import ffmpeg as ffm
from capeng.core.util import CmdError, sh
from capeng.plugins.video.subtitles import write_srt

from .speech import RATE

TEMPLATES = {name: Path(__file__).with_name(f"{name}.html") for name in ("fob", "cta")}
VIDEO_CODEC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
               "-pix_fmt", "yuv420p", "-threads:v", "4", "-video_track_timescale", "90000"]
AUDIO_FORMAT = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"


def normalize(settings, destination: Path, shot: dict, spec: tuple[int, int, int]) -> None:
    width, height, fps = spec
    source = shot["source"]
    meta = ffm.probe(settings, source)
    if shot["out"] > meta["duration"] + 1e-6:
        raise CmdError(f"{shot['id']} 的出点超过素材时长")
    if shot["protected"] and not meta["has_audio"]:
        raise CmdError(f"保护区 {shot['id']} 的素材需要原声")
    # FFmpeg applies the input display matrix before the fit filter.
    args = ["-ss", str(shot["in"]), "-i", str(source)]
    if not meta["has_audio"]:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    frames = shot["frames"]
    duration = shot["duration"]
    cover = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1"
    tail = f"tpad=stop_mode=clone:stop={frames}"
    if shot["fit"] == "blur-fit":
        fit = f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
        vf = (f"[0:v:0]fps={fps},split=2[back][front];[back]{cover},gblur=sigma=30[blur];"
              f"[front]{fit}[full];[blur][full]overlay=(W-w)/2:(H-h)/2,{tail}[video]")
        video = ["-filter_complex_threads", "2", "-filter_complex", vf, "-map", "[video]"]
    else:
        video = ["-map", "0:v:0", "-vf", f"fps={fps},{cover},{tail}"]
    ffm.run(settings, ["-v", "error", *args, *video,
                  "-map", "0:a:0" if meta["has_audio"] else "1:a:0",
                  "-af", f"aresample=48000,apad=whole_len={round(duration * RATE)}",
                  "-frames:v", str(frames), "-t", f"{duration:.9f}",
                  *VIDEO_CODEC, "-ac", "2", "-c:a", "pcm_s24le", str(destination)])


def render_layer(destination: Path, cli: Path, env: dict, spec: tuple[int, int, int], template: Path, data: dict) -> None:
    width, height, _ = spec
    cwd = destination.parent
    html = template.read_text(encoding="utf-8")
    html = html.replace("1080", str(width)).replace("1920", str(height))
    (cwd / "index.html").write_text(html, encoding="utf-8")
    (cwd / "variables.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    result = sh([str(cli), "render", ".", "--format", "mov", "--fps", "1",
                 "--workers", "1", "--strict-variables", "--variables-file", "variables.json",
                 "--output", str(destination)], cwd=cwd, timeout=120, env=env)
    for line in result.stderr.splitlines():
        if "[WARN]" in line or "non-blocking" in line:
            print(line[:250], file=sys.stderr)


def subtitles(destination: Path, cues: list[dict], absolute: bool = False) -> None:
    rows = []
    for cue in cues:
        offset = cue["shot_start"] if absolute else 0
        rows.append({"start": cue["start"] + offset, "end": cue["end"] + offset,
                     "words": [{"w": cue["caption"]}]})
    write_srt(destination, rows, "en")


def compose(settings, destination: Path, base: dict, layers: list[dict], cues: list[dict]) -> None:
    cwd = destination.parent
    args = ["-v", "error", "-i", base["path"]]
    filters = []
    video = "0:v"
    for index, overlay in enumerate(layers, 1):
        args += ["-i", overlay["path"]]
        start, end = overlay["start"], overlay["end"]
        target = f"layer{index}"
        filters.append(f"[{video}][{index}:v]overlay=enable='gte(t,{start})*lt(t,{end})'[{target}]")
        video = target
    style = "FontName=Arial,FontSize=10,Outline=1,Shadow=0,BorderStyle=3,BackColour=&H70000000,MarginV=22"
    if cues:
        # Render all local cues as one track so libass handles their boundaries together.
        subtitles(cwd / "captions.srt", cues)
        filters.append(f"[{video}]subtitles=captions.srt:force_style='{style}'[captioned]")
        video = "captioned"
    if filters:
        args += ["-filter_complex_threads", "2", "-filter_complex", ";".join(filters),
                 "-map", f"[{video}]", *VIDEO_CODEC]
    else:
        args += ["-map", "0:v:0", "-c:v", "copy", "-video_track_timescale", "90000"]
    ffm.run(settings, [*args, "-an", str(destination)], cwd=cwd)


def wav_output(label: str, target: str) -> list[str]:
    return ["-map", f"[{label}]", "-c:a", "pcm_s24le", target]


def audio(settings, cwd: Path, shots: dict, bases: dict, cues: list[dict], fps: int, gain: float,
          duck_original: bool = False) -> None:
    args = ["-v", "error", "-filter_complex_threads", "2"]
    filters = []
    orig = []
    voice = []
    protected = []
    for ident, shot in shots.items():
        index = len(orig)
        args += ["-i", bases[ident]["path"]]
        n = round(shot["duration"] * RATE)
        level = 0 if shot["protected"] else (-6 if duck_original else -22)
        filters.append(f"[{index}:a]{AUDIO_FORMAT},apad=whole_len={n},atrim=end_sample={n},"
                       f"asetpts=PTS-STARTPTS,volume={level}dB[src{index}]")
        orig.append(f"[src{index}]")
        if shot["protected"]:
            start_frame = shot["start_frame"]
            a = round(start_frame * RATE / fps)
            b = round((start_frame + shot["frames"]) * RATE / fps)
            protected.append(f"gte(n,{a})*lt(n,{b})")
    total = sum(shot["frames"] for shot in shots.values()) / fps
    total_samples = round(total * RATE)
    original_split = "original_detector" if duck_original else "original_mix"
    filters.append("".join(orig) + f"concat=n={len(orig)}:v=0:a=1,asplit=2[original][{original_split}]")
    for index, cue in enumerate(cues):
        args += ["-i", cue["wav"]]
        delay = round(cue["shot_start"] * RATE) + cue["offset_samples"]
        filters.append(f"[{len(orig) + index}:a]{AUDIO_FORMAT},volume=1.6,adelay={delay}S:all=1[v{index}]")
        voice.append(f"[v{index}]")
    if voice:
        pre = "".join(voice) + f"amix=inputs={len(voice)}:normalize=0,"
    else:
        pre = "anullsrc=r=48000:cl=stereo,"
    detector = "asplit=4[vo][detector][vo_mix][original_vo]" if duck_original else "asplit=3[vo][detector][vo_mix]"
    filters.append(f"{pre}apad=whole_len={total_samples},atrim=end_sample={total_samples},{detector}")

    # An original two-channel musical bed with a pulsing C-major harmony.
    left = "(.37*sin(2*PI*130.813*t)+.26*sin(2*PI*195.998*t)+.21*sin(2*PI*261.626*t))"
    right = "(.33*sin(2*PI*130.813*t)+.24*sin(2*PI*164.814*t)+.21*sin(2*PI*261.626*t))"
    pulse = "*(0.64+0.17*sin(2*PI*1.5*t)+0.12*sin(2*PI*.375*t))"
    gate = "+".join(protected) or "0"
    filters.append(f"aevalsrc='{left}{pulse}|{right}{pulse}':s=48000:d={total:.9f},"
                   f"volume={gain}dB,aeval='if({gate},0,val(0))|if({gate},0,val(1))',"
                   f"atrim=end_sample={total_samples},asplit=2[bed_solo][bed]")
    filters.append("[bed][detector]sidechaincompress=threshold=0.006:ratio=4:attack=8:"
                   f"release=440:knee=2.5:detection=rms,apad=whole_len={total_samples},"
                   f"atrim=end_sample={total_samples},asplit=2[bgm][bgm_mix]")
    if duck_original:
        filters.extend([
            "[original_detector]asplit=2[original_dry][original_wet]",
            "[original_wet][original_vo]sidechaincompress=threshold=0.002:ratio=8:"
            "attack=5:release=300:knee=2.5:detection=rms[original_ducked]",
            "[original_dry][original_ducked]amerge=inputs=2,"
            f"aeval='if({gate},val(0),val(2))|if({gate},val(1),val(3))':c=stereo,"
            f"apad=whole_len={total_samples},atrim=end_sample={total_samples},"
            "asplit=2[original_mix][original_sidechain]",
        ])
    filters.append("[original_mix][vo_mix][bgm_mix]amix=inputs=3:normalize=0[mix]")
    original_export = wav_output("original_sidechain", "original-sidechain.wav") if duck_original else []
    ffm.run(settings, [*args, "-filter_complex", ";".join(filters),
                  *wav_output("original", "original.wav"), *wav_output("vo", "vo.wav"),
                  *wav_output("bed_solo", "bgm-solo.wav"), *wav_output("bgm", "bgm.wav"),
                  *original_export, *wav_output("mix", "mix.wav")], cwd=cwd)


def finish(settings, cwd: Path, clips: list[dict], loudness: dict) -> tuple[Path, dict]:
    def quote(path: str) -> str:
        return "'" + path.replace("'", "'\\''") + "'"

    concat = cwd / "shots.ffconcat"
    concat.write_text("ffconcat version 1.0\n" + "".join(f"file {quote(c['path'])}\n" for c in clips),
                      encoding="utf-8")
    mix = cwd / "mix.wav"
    I, TP, LRA = (loudness[name] for name in ("I", "TP", "LRA"))
    m = ffm.measure_loudnorm(settings, mix, I, TP, LRA)
    af = (f"loudnorm=I={I}:TP={TP}:LRA={LRA}:measured_I={m['input_i']}:"
          f"measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
          f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:"
          "linear=true,aresample=48000")
    output = cwd / "final.mp4"
    ffm.run(settings, ["-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-i", str(mix),
                  "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", af,
                  "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)])
    stats = ffm.measure_loudnorm(settings, output, I, TP, LRA)
    return output, {"first_pass": m, "output_i": float(stats["input_i"]),
                    "output_tp": float(stats["input_tp"]), **ffm.probe(settings, output)}
