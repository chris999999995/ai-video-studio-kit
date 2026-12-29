#!/usr/bin/env python3
"""AI 短视频全自动后期包装批处理脚本（统一片尾贴图 + ASR 校偏烧录字幕 + 双遍 -14 LUFS 响度统一）。

特点：
- 不改动原始输入视频；所有中间缓存与成品输出到指定目录（默认 /tmp/dg_terminal_poc/post）。
- 自动调用本机 Google Chrome 无头渲染 1080x1920 透明背景金属质感片尾贴图 PNG（可缓存复用）。
- 通过本机静态 ffmpeg（带 libass）完成 1080x1920 升格/裁切、末尾 3s 淡入+微缩放叠图、白字黑边字幕烧录、双遍 loudnorm (-14 LUFS) 响度统一与 ebur128 复测。
- 语音打轴支持连接局域网 GPU 机器（mlx_whisper）或本机 mlx_whisper，并自动读取同名前缀提示词 .md 中的定稿台词进行零错字强制对齐校偏。

用法示例：
  python3 batch_post_package.py \
    --input /tmp/dg_terminal_poc/raw \
    --prompts-dir /tmp/dg_terminal_poc/prompts \
    --output-dir /tmp/dg_terminal_poc/post
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEFAULT_MINI_HOST = "mini"
DEFAULT_MINI_PY = "~/.local/share/capeng/venv/bin/python"
DEFAULT_WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"

# 兜底纠偏表（未匹配到定稿提示词文件时使用）
FALLBACK_CORRECTIONS = {
    "巨深智能": "具身智能",
    "具深智能": "具身智能",
    "智起终端": "智启终端",
    "智企终端": "智启终端",
    "程妖宁": "诚邀您",
    "成妖宁": "诚邀您",
    "陈妖宁": "诚邀您",
    "东馆": "东莞",
    "专流动动": "交流活动",
}

CN_NUM_MAP = {
    "十二月十日": "12月10日",
    "十二月九日至十日": "12月9日至10日",
    "二零二六年": "2026年",
}

ENDCARD_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: 1080px;
    height: 1920px;
    background: transparent !important;
    overflow: hidden;
    font-family: "PingFang SC", "Hiragino Sans GB", "STHeiti", "Heiti SC", sans-serif;
  }}
  .canvas {{
    position: relative;
    width: 1080px;
    height: 1920px;
    background: transparent;
  }}
  .lockup {{
    position: absolute;
    left: 0;
    right: 0;
    top: 47%;
    transform: translateY(-50%);
    display: flex;
    justify-content: center;
    align-items: center;
  }}
  .card {{
    position: relative;
    width: 100%;
    background:
      radial-gradient(ellipse 72% 75% at 50% 45%, rgba(28, 98, 210, 0.24) 0%, rgba(10, 28, 62, 0.08) 58%, rgba(3, 7, 17, 0) 100%),
      linear-gradient(165deg, #030711 0%, #071329 50%, #030711 100%);
    padding: 96px 36px 92px;
    box-shadow:
      0 -24px 48px rgba(2, 6, 15, 0.82),
      0 24px 48px rgba(2, 6, 15, 0.82);
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
  }}
  .card::before,
  .card::after {{
    content: "";
    position: absolute;
    left: 0;
    right: 0;
    height: 3px;
    background: linear-gradient(
      90deg,
      rgba(64, 172, 255, 0) 0%,
      rgba(64, 172, 255, 0.35) 18%,
      rgba(155, 224, 255, 0.95) 50%,
      rgba(64, 172, 255, 0.35) 82%,
      rgba(64, 172, 255, 0) 100%
    );
    box-shadow: 0 0 18px rgba(64, 172, 255, 0.65);
  }}
  .card::before {{ top: 0; }}
  .card::after {{ bottom: 0; }}
  .lines-wrap {{
    transform: skewX(-7deg);
    display: flex;
    flex-direction: column;
    align-items: center;
  }}
  .line {{
    position: relative;
    display: inline-block;
    font-weight: 900;
    line-height: 1.22;
    white-space: nowrap;
  }}
  .line::before {{
    content: attr(data-text);
    position: absolute;
    inset: 0;
    z-index: 1;
    color: #09101d;
    -webkit-text-stroke: var(--stroke, 10px) #070d18;
    text-shadow:
      0 5px 14px rgba(0, 0, 0, 0.92),
      0 0 24px rgba(64, 172, 255, 0.55),
      0 0 46px rgba(28, 120, 255, 0.30);
  }}
  .line > span {{
    position: relative;
    z-index: 2;
    background: linear-gradient(
      180deg,
      #ffffff 0%,
      #f2f7ff 34%,
      #9bb2ce 55%,
      #e8f1fc 78%,
      #b7cae0 100%
    );
    -webkit-background-clip: text;
    background-clip: text;
    -webkit-text-fill-color: transparent;
  }}
  .l1 {{ font-size: 74px; letter-spacing: 3px; --stroke: 11px; }}
  .l2 {{ font-size: 64px; letter-spacing: 1px; --stroke: 10px; margin-top: 8px; }}
  .divider {{
    width: 420px;
    height: 2px;
    margin: 26px auto 22px;
    background: linear-gradient(
      90deg,
      rgba(120, 195, 255, 0) 0%,
      rgba(140, 210, 255, 0.75) 50%,
      rgba(120, 195, 255, 0) 100%
    );
  }}
  .l3 {{ font-size: 46px; letter-spacing: 2px; --stroke: 7px; font-weight: 800; }}
  .l4 {{ font-size: 46px; letter-spacing: 2px; --stroke: 7px; margin-top: 10px; font-weight: 800; }}
</style>
</head>
<body>
  <div class="canvas">
    <div class="lockup">
      <div class="card">
        <div class="lines-wrap">
          <div class="line l1" data-text="{l1}"><span>{l1}</span></div>
          <div class="line l2" data-text="{l2}"><span>{l2}</span></div>
          <div class="divider"></div>
          <div class="line l3" data-text="{l3}"><span>{l3}</span></div>
          <div class="line l4" data-text="{l4}"><span>{l4}</span></div>
        </div>
      </div>
    </div>
  </div>
</body>
</html>
"""


def find_ffmpeg(explicit: str | None = None) -> str:
    cands = [explicit] if explicit else []
    cands += [
        DEFAULT_FFMPEG,
        shutil.which("ffmpeg"),
        "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
    ]
    for c in cands:
        if c and Path(c).exists():
            res = subprocess.run([c, "-hide_banner", "-filters"], capture_output=True, text=True)
            if re.search(r"^\s*\S+\s+subtitles\s", res.stdout, re.M):
                return c
    raise RuntimeError("找不到支持 libass (subtitles 滤镜) 的 ffmpeg")


def run_cmd(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"命令失败 ({res.returncode}): {' '.join(cmd[:6])}\n{res.stderr[-1500:]}")
    return res


def probe_video_ffmpeg(ffmpeg: str, path: Path) -> dict:
    """不依赖 ffprobe，直接解析 ffmpeg -i 输出获取宽、高、fps、时长、音频流与码率。"""
    res = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    err = res.stderr
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not m_dur:
        raise RuntimeError(f"无法读取视频时长: {path}")
    h, m, s = int(m_dur.group(1)), int(m_dur.group(2)), float(m_dur.group(3))
    duration = h * 3600 + m * 60 + s
    m_br = re.search(r"bitrate:\s*(\d+)\s*kb/s", err)
    bitrate_kbps = int(m_br.group(1)) if m_br else None
    m_v = re.search(r"Stream #\d+:\d+.*?Video:.*?,\s*(\d+)x(\d+)", err)
    if not m_v:
        raise RuntimeError(f"没有视频流: {path}")
    width, height = int(m_v.group(1)), int(m_v.group(2))
    m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", err)
    fps = float(m_fps.group(1)) if m_fps else 30.0
    has_audio = "Audio:" in err
    return {
        "width": width,
        "height": height,
        "fps": fps,
        "duration": round(duration, 3),
        "bitrate_kbps": bitrate_kbps,
        "has_audio": has_audio,
    }


def render_endcard_png(chrome_bin: str, out_png: Path, l1: str, l2: str, l3: str, l4: str) -> Path:
    import html as html_lib

    if not Path(chrome_bin).exists():
        raise RuntimeError(f"找不到 Chrome: {chrome_bin}")
    out_png.parent.mkdir(parents=True, exist_ok=True)
    html_path = out_png.with_suffix(".html")
    html_content = ENDCARD_HTML_TEMPLATE.format(
        l1=html_lib.escape(l1),
        l2=html_lib.escape(l2),
        l3=html_lib.escape(l3),
        l4=html_lib.escape(l4),
    )
    html_path.write_text(html_content, encoding="utf-8")
    prof = tempfile.mkdtemp(prefix="dg-chrome-")
    try:
        cmd = [
            chrome_bin,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--mute-audio",
            "--default-background-color=00000000",
            f"--user-data-dir={prof}",
            "--window-size=1080,1920",
            "--force-device-scale-factor=1",
            f"--screenshot={out_png}",
            f"file://{html_path.resolve()}",
        ]
        run_cmd(cmd)
    finally:
        subprocess.run(["pkill", "-9", "-f", f"--user-data-dir={prof}"], capture_output=True)
        shutil.rmtree(prof, ignore_errors=True)
    if not out_png.exists() or out_png.stat().st_size == 0:
        raise RuntimeError(f"Chrome 未生成透明贴图: {out_png}")
    return out_png


def run_asr(wav_path: Path, asr_host: str, mini_py: str, model: str) -> dict:
    py_code = (
        "import json, sys, mlx_whisper; "
        f"r = mlx_whisper.transcribe(sys.argv[1], path_or_hf_repo={model!r}, "
        "word_timestamps=True, language='zh', condition_on_previous_text=False, verbose=None); "
        "segs = [{'start': float(s['start']), 'end': float(s['end']), 'text': s.get('text','').strip(), "
        "'words': [{'w': w.get('word',''), 's': float(w['start']), 'e': float(w['end'])} "
        "for w in s.get('words', []) if w.get('word','').strip()]} for s in r.get('segments', [])]; "
        "print(json.dumps({'language': r.get('language','zh'), 'segments': segs}, ensure_ascii=False))"
    )
    if asr_host == "local":
        res = run_cmd([sys.executable, "-c", py_code, str(wav_path)])
        return json.loads(res.stdout)

    # 通过 stdin 流传 wav 给 mini，免留临时文件，1-2 秒返回 JSON
    remote_name = f"/tmp/dg_asr_{os.getpid()}_{int(time.time() * 1000)}.wav"
    run_cmd(["scp", "-q", str(wav_path), f"{asr_host}:{remote_name}"])
    try:
        remote_cmd = (
            'PATH="/opt/homebrew/opt/ffmpeg-full/bin:/opt/homebrew/bin:$PATH" '
            f'HF_HUB_OFFLINE=1 {mini_py} -c {shlex.quote(py_code)} {shlex.quote(remote_name)}'
        )
        res = run_cmd(["ssh", asr_host, remote_cmd])
        return json.loads(res.stdout)
    finally:
        subprocess.run(["ssh", asr_host, f"rm -f {shlex.quote(remote_name)}"], capture_output=True)


def extract_dialogue_from_prompt(prompt_path: Path) -> list[str]:
    """从四段式提示词 .md 文件中按顺序提取【逐镜头】台词。"""
    text = prompt_path.read_text(encoding="utf-8")
    m = re.search(r"^\s*【逐镜头】", text, re.M)
    body = text[m.start():] if m else text
    m_end = re.search(r"^\s*【声音】", body, re.M)
    if m_end:
        body = body[:m_end.start()]
    lines = re.findall(r"台词[^：:]*[：:]\s*[「“\"](.*?)[」”\"]", body)
    return [ln.strip() for ln in lines if ln.strip()]


def match_prompt_for_video(video_path: Path, prompts_dir: Path | None) -> Path | None:
    if not prompts_dir or not prompts_dir.exists():
        return None
    stem = video_path.stem
    prefix = stem.split("_")[0]
    mds = sorted(prompts_dir.glob("*.md"))
    for p in mds:
        if p.stem == stem or p.stem.startswith(prefix + "_") or p.stem.startswith(prefix):
            return p
    return None


def _expand_num_for_match(s: str) -> str:
    """将常见数字日期转为汉字读音长度以提升与 ASR 字节对齐精度（不改变展示文本）。"""
    s = s.replace("12月10日", "十二月十日")
    s = s.replace("12月9日至10日", "十二月九日至十日")
    s = s.replace("2026", "二零二六")
    return s


def _display_normalize(s: str) -> str:
    for k, v in CN_NUM_MAP.items():
        s = s.replace(k, v)
    return s


def split_clauses(text: str, max_chars: int = 14) -> list[str]:
    """按标点切分成自然短句，超长分句尽量按字数均分，每条适合单行竖屏展示。"""
    raw_clauses = [c.strip() for c in re.split(r"[，。！？、；：,\.!?;:…]+", text) if c.strip()]
    out = []
    for c in raw_clauses:
        disp = _display_normalize(c)
        if len(disp) <= max_chars:
            out.append(disp)
        else:
            n = (len(disp) + max_chars - 1) // max_chars
            step = (len(disp) + n - 1) // n
            for i in range(0, len(disp), step):
                part = disp[i : i + step].strip()
                if part:
                    out.append(part)
    return out


def _flatten_asr_chars(transcript: dict) -> list[tuple[str, float, float]]:
    """将 ASR word_timestamps 展平为单字时间流 [(char, start, end)]。"""
    chars: list[tuple[str, float, float]] = []
    punct_re = re.compile(r"[\s，。！？、；：,.!?;:…「」『』“”\"'（）()《》·~～]+")
    for seg in transcript.get("segments", []):
        words = seg.get("words") or []
        if not words:
            txt = punct_re.sub("", seg.get("text", ""))
            if not txt:
                continue
            dt = (seg["end"] - seg["start"]) / len(txt)
            for idx, ch in enumerate(txt):
                chars.append((ch, seg["start"] + idx * dt, seg["start"] + (idx + 1) * dt))
            continue
        for w in words:
            tok = _expand_num_for_match(punct_re.sub("", w["w"]))
            if not tok:
                continue
            dt = max(w["e"] - w["s"], 0.02) / len(tok)
            for idx, ch in enumerate(tok):
                chars.append((ch, w["s"] + idx * dt, w["s"] + (idx + 1) * dt))
    return chars


def build_aligned_cues(transcript: dict, script_lines: list[str] | None, total_dur: float) -> list[dict]:
    """结合 ASR 词级时间戳与定稿台词，生成零错字且时间轴精准对齐的字幕条目。"""
    if not script_lines:
        # 无定稿台词时，使用 ASR 分段 + 兜底词典纠偏
        cues = []
        for seg in transcript.get("segments", []):
            txt = re.sub(r"[，。！？、；：,.!?;:…]+$", "", seg["text"].strip())
            for k, v in FALLBACK_CORRECTIONS.items():
                txt = txt.replace(k, v)
            for part in split_clauses(txt, max_chars=14):
                cues.append({"start": seg["start"], "end": seg["end"], "text": part})
        # 若一个 segment 拆了多条，按字数均分时间
        fixed = []
        i = 0
        while i < len(cues):
            j = i
            while j < len(cues) and cues[j]["start"] == cues[i]["start"] and cues[j]["end"] == cues[i]["end"]:
                j += 1
            if j - i == 1:
                fixed.append(cues[i])
            else:
                st, en = cues[i]["start"], cues[i]["end"]
                tot = sum(len(c["text"]) for c in cues[i:j]) or 1
                cur = st
                for c in cues[i:j]:
                    dur = (en - st) * (len(c["text"]) / tot)
                    fixed.append({"start": cur, "end": cur + dur, "text": c["text"]})
                    cur += dur
            i = j
        return fixed

    # 有定稿台词：把所有台词拆成展示短句，同时记录每个短句的口语匹配字符串
    clauses = []
    for ln in script_lines:
        for disp in split_clauses(ln, max_chars=14):
            match_str = _expand_num_for_match(disp)
            clauses.append({"disp": disp, "match": match_str})

    asr_chars = _flatten_asr_chars(transcript)
    if not asr_chars:
        step = total_dur / max(len(clauses), 1)
        return [{"start": i * step, "end": (i + 1) * step, "text": c["disp"]} for i, c in enumerate(clauses)]

    ref_stream = "".join(c["match"] for c in clauses)
    asr_stream = "".join(ch for ch, _, _ in asr_chars)

    sm = difflib.SequenceMatcher(None, ref_stream.upper(), asr_stream.upper(), autojunk=False)
    ref_times: list[tuple[float, float] | None] = [None] * len(ref_stream)

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                _, s_t, e_t = asr_chars[j1 + k]
                ref_times[i1 + k] = (s_t, e_t)
        elif tag == "replace":
            span_s = asr_chars[j1][1]
            span_e = asr_chars[j2 - 1][2]
            cnt = max(i2 - i1, 1)
            dt = (span_e - span_s) / cnt
            for k in range(i2 - i1):
                ref_times[i1 + k] = (span_s + k * dt, span_s + (k + 1) * dt)

    # 插值填补极少数 delete 缺口
    for idx in range(len(ref_times)):
        if ref_times[idx] is None:
            prev_t = next((ref_times[p][1] for p in range(idx - 1, -1, -1) if ref_times[p] is not None), 0.0)
            next_t = next((ref_times[n][0] for n in range(idx + 1, len(ref_times)) if ref_times[n] is not None), total_dur)
            ref_times[idx] = (prev_t, max(prev_t + 0.08, next_t))

    cues = []
    pos = 0
    for c in clauses:
        n = len(c["match"])
        ts = ref_times[pos : pos + n]
        pos += n
        st = min(t[0] for t in ts)
        en = max(t[1] for t in ts)
        cues.append({"start": st, "end": min(en, total_dur), "text": c["disp"]})

    # 保证单调不重叠且尾镜自然收口
    for i in range(len(cues) - 1):
        if cues[i]["end"] > cues[i + 1]["start"]:
            cues[i]["end"] = cues[i + 1]["start"]
    return [c for c in cues if c["end"] - c["start"] > 0.05]


def _ts_ass(t: float) -> str:
    cs = int(round(max(t, 0.0) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def write_ass_file(path: Path, cues: list[dict], w: int = 1080, h: int = 1920,
                   font: str = "PingFang SC", fontsize: int = 62, margin_v: int = 520) -> None:
    """生成对齐参考片底部居中白字黑边样式的 ASS 字幕文件。"""
    head = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {w}",
        f"PlayResY: {h}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Sub,{font},{fontsize},&H00FFFFFF,&H000000FF,&H00000000,&H90000000,"
        f"-1,0,0,0,100,100,1,0,1,6,2,2,64,64,{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = []
    for c in cues:
        txt = c["text"].replace("\\", "").replace("{", "（").replace("}", "）")
        events.append(f"Dialogue: 0,{_ts_ass(c['start'])},{_ts_ass(c['end'])},Sub,,0,0,0,,{txt}")
    path.write_text("\n".join(head + events) + "\n", encoding="utf-8")


def measure_loudnorm(ffmpeg: str, src: Path, I: float = -14.0, TP: float = -1.5, LRA: float = 11.0) -> dict:
    res = run_cmd([
        ffmpeg, "-hide_banner", "-nostdin", "-i", str(src), "-vn",
        "-af", f"loudnorm=I={I}:TP={TP}:LRA={LRA}:print_format=json",
        "-f", "null", "-",
    ])
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", res.stderr, re.S)
    if not m:
        raise RuntimeError(f"loudnorm 测量失败: {src}")
    return json.loads(m.group(0))


def measure_ebur128(ffmpeg: str, path: Path) -> float:
    res = run_cmd([ffmpeg, "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-af", "ebur128", "-f", "null", "-"])
    vals = re.findall(r"^\s*I:\s*(-?[\d.]+)\s*LUFS", res.stderr, re.M)
    if not vals:
        raise RuntimeError(f"ebur128 复测失败: {path}")
    return float(vals[-1])


def process_one_video(
    ffmpeg: str,
    video_path: Path,
    endcard_png: Path,
    work_dir: Path,
    output_dir: Path,
    prompt_path: Path | None,
    asr_host: str,
    mini_py: str,
    whisper_model: str,
    endcard_dur: float,
    fade_dur: float,
    margin_v: int,
) -> dict:
    t0 = time.time()
    stem = video_path.stem
    meta = probe_video_ffmpeg(ffmpeg, video_path)
    dur = meta["duration"]
    end_start = max(0.0, round(dur - endcard_dur, 3))

    wav_path = work_dir / f"{stem}_16k.wav"
    ass_path = work_dir / f"{stem}.ass"
    transcript_path = work_dir / f"{stem}_transcript.json"
    out_mp4 = output_dir / f"{stem}_packaged.mp4"

    # 1. ASR + 校偏字幕
    cues = []
    lm = None
    if meta["has_audio"]:
        run_cmd([ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", str(wav_path)])
        transcript = run_asr(wav_path, asr_host, mini_py, whisper_model)
        transcript_path.write_text(json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8")
        script_lines = extract_dialogue_from_prompt(prompt_path) if prompt_path else None
        cues = build_aligned_cues(transcript, script_lines, dur)
        write_ass_file(ass_path, cues, w=1080, h=1920, margin_v=margin_v)
        lm = measure_loudnorm(ffmpeg, video_path)
        wav_path.unlink(missing_ok=True)
    else:
        write_ass_file(ass_path, [], w=1080, h=1920, margin_v=margin_v)

    # 2. 合成：1080x1920 + 末尾全宽不透明贴图（fade_dur<=0 时直接实底硬切防乱码闪现）+ 烧录 ASS 字幕 + 双遍 -14 LUFS
    if fade_dur > 0:
        pop_dur = max(fade_dur, 0.35)
        card_chain = (
            f"[1:v]format=rgba,fade=t=in:st=0:d={fade_dur}:alpha=1,"
            f"scale='if(lt(t,{pop_dur}),1080*(0.94+0.06*(t/{pop_dur})),1080)':"
            f"'if(lt(t,{pop_dur}),1920*(0.94+0.06*(t/{pop_dur})),1920)':eval=frame,"
            f"setpts=PTS+{end_start}/TB[card];"
        )
    else:
        card_chain = f"[1:v]format=rgba,setpts=PTS+{end_start}/TB[card];"

    ov_filter = (
        card_chain
        + f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop=1080:1920,setsar=1[base];"
        f"[base][card]overlay=(W-w)/2:(H-h)/2:enable='gte(t,{end_start})':eof_action=pass[with_card];"
        f"[with_card]subtitles={ass_path.name}:fontsdir=/System/Library/Fonts[v]"
    )

    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-y",
        "-i", str(video_path.resolve()),
        "-loop", "1", "-t", f"{endcard_dur + 0.2:.2f}", "-i", str(endcard_png.resolve()),
        "-filter_complex", ov_filter,
        "-map", "[v]",
    ]
    if meta["has_audio"] and lm:
        af = (
            f"loudnorm=I=-14:TP=-1.5:LRA=11:"
            f"measured_I={lm['input_i']}:measured_TP={lm['input_tp']}:"
            f"measured_LRA={lm['input_lra']}:measured_thresh={lm['input_thresh']}:"
            f"offset={lm['target_offset']}:linear=true,aresample=48000"
        )
        cmd += ["-map", "0:a:0", "-af", af, "-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    else:
        cmd += ["-an"]

    cmd += [
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(out_mp4.resolve()),
    ]
    run_cmd(cmd, cwd=work_dir)

    # 3. 验收探针 + 抽帧（中段字幕帧 5.0s + 片尾贴图帧 dur-1.0s）
    out_meta = probe_video_ffmpeg(ffmpeg, out_mp4)
    out_lufs = measure_ebur128(ffmpeg, out_mp4) if meta["has_audio"] else None

    frame_mid = work_dir / f"{stem}_frame_mid.jpg"
    frame_end = work_dir / f"{stem}_frame_end.jpg"
    t_mid = round(min(5.0, max(1.5, dur * 0.35)), 2)
    t_end = round(max(end_start + 1.0, dur - 1.0), 2)
    run_cmd([ffmpeg, "-hide_banner", "-nostdin", "-y", "-ss", str(t_mid), "-i", str(out_mp4), "-frames:v", "1", "-q:v", "2", str(frame_mid)])
    run_cmd([ffmpeg, "-hide_banner", "-nostdin", "-y", "-ss", str(t_end), "-i", str(out_mp4), "-frames:v", "1", "-q:v", "2", str(frame_end)])

    elapsed = round(time.time() - t0, 2)
    return {
        "input": str(video_path),
        "output": str(out_mp4),
        "prompt_used": str(prompt_path) if prompt_path else None,
        "resolution": f"{out_meta['width']}x{out_meta['height']}",
        "fps": out_meta["fps"],
        "duration": out_meta["duration"],
        "bitrate_kbps": out_meta["bitrate_kbps"],
        "size_bytes": out_mp4.stat().st_size,
        "source_lufs": float(lm["input_i"]) if lm else None,
        "output_lufs": out_lufs,
        "subtitle_cues": len(cues),
        "cues_preview": [f"{c['start']:.2f}-{c['end']:.2f} {c['text']}" for c in cues],
        "frames": {"mid": str(frame_mid), "end": str(frame_end)},
        "elapsed_sec": elapsed,
    }


def collect_inputs(items: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in items:
        p = Path(raw).expanduser().resolve()
        if p.is_dir():
            files.extend(sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() == ".mp4"))
        elif p.is_file():
            files.append(p)
        else:
            raise FileNotFoundError(f"输入路径不存在: {p}")
    if not files:
        raise RuntimeError("未找到任何 .mp4 输入文件")
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description="AI 视频全自动后期包装批处理（统一片尾贴图 + 字幕 + -14 LUFS）")
    ap.add_argument("--input", nargs="+", required=True, help="输入 mp4 文件路径或包含 mp4 的目录")
    ap.add_argument("--prompts-dir", default=None, help="定稿提示词 .md 目录（按前缀自动匹配并强制校偏台词）")
    ap.add_argument("--output-dir", default="/tmp/dg_terminal_poc/post", help="成品 mp4 输出目录")
    ap.add_argument("--work-dir", default=None, help="中间缓存与抽帧目录（默认同 output-dir/cache）")
    ap.add_argument("--endcard-png", default=None, help="现成 1080x1920 透明贴图 PNG；不传则用 Chrome 自动渲染")
    ap.add_argument("--line1", default="2026大湾区（东莞）")
    ap.add_argument("--line2", default="智能终端创新生态交流活动")
    ap.add_argument("--line3", default="12月9日至10日")
    ap.add_argument("--line4", default="东莞会展国际酒店")
    ap.add_argument("--endcard-dur", type=float, default=3.15, help="片尾贴图显示秒数（默认末尾 3.15s）")
    ap.add_argument("--fade-dur", type=float, default=0.0, help="片尾贴图淡入秒数（默认 0.0 实底硬切防乱码闪现）")
    ap.add_argument("--sub-margin-v", type=int, default=520, help="1080x1920 下字幕距底边距像素（默认 520）")
    ap.add_argument("--asr-host", default=DEFAULT_MINI_HOST, help="ASR 执行端：mini（SSH）或 local")
    ap.add_argument("--mini-py", default=DEFAULT_MINI_PY)
    ap.add_argument("--whisper-model", default=DEFAULT_WHISPER_MODEL)
    ap.add_argument("--ffmpeg", default=None)
    ap.add_argument("--chrome", default=DEFAULT_CHROME)
    args = ap.parse_args()

    ffmpeg = find_ffmpeg(args.ffmpeg)
    inputs = collect_inputs(args.input)
    prompts_dir = Path(args.prompts_dir).expanduser().resolve() if args.prompts_dir else None
    output_dir = Path(args.output_dir).expanduser().resolve()
    work_dir = Path(args.work_dir).expanduser().resolve() if args.work_dir else (output_dir / "cache")
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    if args.endcard_png:
        endcard_png = Path(args.endcard_png).expanduser().resolve()
        if not endcard_png.exists():
            raise FileNotFoundError(f"片尾贴图不存在: {endcard_png}")
    else:
        endcard_png = work_dir / "endcard_1080x1920.png"
        render_endcard_png(args.chrome, endcard_png, args.line1, args.line2, args.line3, args.line4)

    results = []
    t_all = time.time()
    for vp in inputs:
        pp = match_prompt_for_video(vp, prompts_dir)
        res = process_one_video(
            ffmpeg=ffmpeg,
            video_path=vp,
            endcard_png=endcard_png,
            work_dir=work_dir,
            output_dir=output_dir,
            prompt_path=pp,
            asr_host=args.asr_host,
            mini_py=args.mini_py,
            whisper_model=args.whisper_model,
            endcard_dur=args.endcard_dur,
            fade_dur=args.fade_dur,
            margin_v=args.sub_margin_v,
        )
        results.append(res)

    summary = {
        "total_videos": len(results),
        "total_elapsed_sec": round(time.time() - t_all, 2),
        "avg_elapsed_sec": round((time.time() - t_all) / max(len(results), 1), 2),
        "endcard_png": str(endcard_png),
        "results": results,
    }
    report_path = output_dir / "batch_report.json"
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
