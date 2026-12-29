"""转写结果 → 字幕条（cue）→ SRT / 逐词高亮的 ASS。"""
from __future__ import annotations

import re
from pathlib import Path

PUNCT = set("，。！？、；：,.!?;:…—「」『』“”\"'（）()《》·~～")


def _is_cjk(lang: str | None) -> bool:
    return (lang or "").lower().startswith(("zh", "ja", "ko"))


def _clean(token: str, cjk: bool, strip_punct: bool) -> str:
    t = token.strip() if cjk else token
    if strip_punct:
        t = "".join(ch for ch in t if ch not in PUNCT)
    return t


def _ends_with_punct(token: str) -> bool:
    t = token.strip()
    return bool(t) and t[-1] in PUNCT


def _text(words: list[dict], cjk: bool) -> str:
    out = ""
    for w in words:
        t = w["w"]
        if cjk and out and re.match(r"[A-Za-z0-9]", t) and re.search(r"[A-Za-z0-9%]$", out):
            out += " "
        out += t
    return out.strip()


def seg_words(seg: dict, cjk: bool) -> list[dict]:
    """段落有词级时间就用；没有（模型偶尔漏给）就把整段文字按字/词均分到段落时长里，保证不丢字幕。"""
    if seg.get("words"):
        return seg["words"]
    text = (seg.get("text") or "").strip()
    if not text or seg["end"] <= seg["start"]:
        return []
    toks: list[str] = []
    if cjk:
        for ch in text:
            if ch.isspace():
                continue
            if ch in PUNCT and toks:
                toks[-1] += ch
            elif re.match(r"[A-Za-z0-9%.]", ch) and toks and re.search(r"[A-Za-z0-9%.]$", toks[-1]):
                toks[-1] += ch
            else:
                toks.append(ch)
    else:
        toks = [" " + t for t in text.split()]
    step = (seg["end"] - seg["start"]) / len(toks)
    return [{"w": t, "s": seg["start"] + i * step, "e": seg["start"] + (i + 1) * step, "est": True}
            for i, t in enumerate(toks)]


SENT_END = set("。！？!?.…")


def _split_even(clause: list[dict], n: int, cjk: bool) -> list[list[dict]]:
    """把一个过长的分句按字数均分成 n 段（不是贪心塞满，避免最后剩一两个字）。"""
    lens = [len(w["w"].strip()) or 1 for w in clause]
    total = sum(lens)
    out, cur, acc, k = [], [], 0, 1
    for w, ln in zip(clause, lens):
        if cur and k < n and acc + ln / 2 > total * k / n:
            out.append(cur)
            cur, k = [], k + 1
        cur.append(w)
        acc += ln
    if cur:
        out.append(cur)
    return out


def build_cues(transcript: dict, cfg: dict, lang: str | None) -> list[dict]:
    """先按标点切分句，过长分句均分，过短分句（同一句内）合并；每条不超过 max_chars 字、max_seconds 秒。"""
    cjk = _is_cjk(lang or transcript.get("language"))
    max_chars = int(cfg.get("max_chars", 13 if cjk else 30))
    max_sec = float(cfg.get("max_seconds", 3.2))
    strip_punct = bool(cfg.get("strip_punct", cjk))
    sep = " "
    cues: list[dict] = []

    def length(ws):
        return len(_text(ws, cjk))

    def close(ws):
        if not ws:
            return
        ws = [dict(x) for x in ws]
        ws[0]["w"] = ws[0]["w"].lstrip()
        cues.append({"start": ws[0]["s"], "end": ws[-1]["e"], "words": ws})

    for seg in transcript.get("segments", []):
        clauses: list[tuple[list[dict], bool]] = []
        cur: list[dict] = []
        for w in seg_words(seg, cjk):
            disp = _clean(w["w"], cjk, strip_punct)
            if disp.strip():
                cur.append({"w": disp, "s": w["s"], "e": w["e"]})
            if cur and _ends_with_punct(w["w"]):
                clauses.append((cur, w["w"].strip()[-1] in SENT_END))
                cur = []
        if cur:
            clauses.append((cur, True))

        pieces: list[tuple[list[dict], bool]] = []
        for c, end in clauses:
            n = max(-(-length(c) // max_chars), -(-int((c[-1]["e"] - c[0]["s"]) * 100) // int(max_sec * 100)), 1)
            parts = _split_even(c, n, cjk) if n > 1 else [c]
            pieces += [(pp, end and i == len(parts) - 1) for i, pp in enumerate(parts)]

        buf, buf_end = [], False
        for pc, end in pieces:
            if buf and not buf_end:
                joined = buf + [{**pc[0], "w": (sep if cjk else " ") + pc[0]["w"].lstrip()}] + pc[1:]
                if length(joined) <= max_chars and pc[-1]["e"] - buf[0]["s"] <= max_sec:
                    buf, buf_end = joined, end
                    continue
            close(buf)
            buf, buf_end = list(pc), end
        close(buf)

    fixes = cfg.get("corrections") or {}
    if fixes:
        cues = [_apply_fixes(c, fixes, cjk) for c in cues]
    for x, y in zip(cues, cues[1:]):
        if x["end"] > y["start"]:
            x["end"] = y["start"]
    return [c for c in cues if c["end"] - c["start"] > 0.05]


def _apply_fixes(cue: dict, fixes: dict, cjk: bool) -> dict:
    """业务线配置的纠错表（专有名词、行业词）。改动的那条字幕按字重新均分时间，其余不动。"""
    text = _text(cue["words"], cjk)
    fixed = text
    for wrong, right in fixes.items():
        fixed = fixed.replace(str(wrong), str(right))
    if fixed == text:
        return cue
    seg = {"start": cue["start"], "end": cue["end"], "text": fixed, "words": []}
    words = seg_words(seg, cjk)
    if words:
        words[0]["w"] = words[0]["w"].lstrip()
    return {**cue, "words": words, "fixed": True}


def _ts_srt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ts_ass(t: float) -> str:
    cs = int(round(max(t, 0) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def write_srt(path: Path, cues: list[dict], lang: str | None) -> None:
    cjk = _is_cjk(lang)
    lines = []
    for i, c in enumerate(cues, 1):
        lines += [str(i), f"{_ts_srt(c['start'])} --> {_ts_srt(c['end'])}", _text(c["words"], cjk), ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def _esc(s: str) -> str:
    return s.replace("\\", "").replace("{", "（").replace("}", "）")


def _style_color(hexc: str, alpha: int = 0) -> str:
    c = hexc.lstrip("#")
    return f"&H{alpha:02X}{c[4:6]}{c[2:4]}{c[0:2]}".upper()


def _ovr_color(hexc: str) -> str:
    c = hexc.lstrip("#")
    return f"&H{c[4:6]}{c[2:4]}{c[0:2]}&".upper()


def write_ass(path: Path, cues: list[dict], w: int, h: int, safe: dict, sub: dict,
              title_cfg: dict, title: str | None, duration: float, lang: str | None) -> None:
    cjk = _is_cjk(lang)
    margin_lr = 70
    primary = sub.get("primary", "#FFFFFF")
    hi = _ovr_color(sub.get("highlight", "#FFD400"))
    back = _ovr_color(primary)
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Sub,{sub.get('font', 'Hiragino Sans GB')},{sub.get('size', 64)},{_style_color(primary)},"
        f"&H000000FF,{_style_color(sub.get('outline', '#000000'))},&H64000000,-1,0,0,0,100,100,0,0,1,"
        f"{sub.get('outline_width', 5)},1,2,{margin_lr},{margin_lr},{safe.get('bottom', 300)},1",
        f"Style: Title,{title_cfg.get('font', 'Hiragino Sans GB')},{title_cfg.get('size', 60)},"
        f"{_style_color(title_cfg.get('color', '#FFFFFF'))},&H000000FF,{_style_color(title_cfg.get('box', '#000000'))},"
        f"{_style_color(title_cfg.get('box', '#000000'))},-1,0,0,0,100,100,0,0,3,14,0,8,{margin_lr},{margin_lr},"
        f"{safe.get('top', 200)},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = []
    if title:
        t = _esc(title).replace("|", "\\N").replace("\n", "\\N")
        events.append(f"Dialogue: 1,{_ts_ass(0)},{_ts_ass(duration)},Title,,0,0,0,,{t}")
    for c in cues:
        ws = c["words"]
        for i, w in enumerate(ws):
            st = c["start"] if i == 0 else w["s"]
            en = ws[i + 1]["s"] if i + 1 < len(ws) else c["end"]
            if en - st <= 0.01:
                continue
            parts = []
            for j, x in enumerate(ws):
                piece = _esc(x["w"])
                if cjk and j > 0 and re.match(r"[A-Za-z0-9]", x["w"]) and re.search(r"[A-Za-z0-9%]$", ws[j - 1]["w"]):
                    piece = " " + piece
                parts.append(f"{{\\1c{hi}}}{piece}{{\\1c{back}}}" if j == i else piece)
            events.append(f"Dialogue: 0,{_ts_ass(st)},{_ts_ass(en)},Sub,,0,0,0,,{''.join(parts).strip()}")
    path.write_text("\n".join(head + events) + "\n", encoding="utf-8")
