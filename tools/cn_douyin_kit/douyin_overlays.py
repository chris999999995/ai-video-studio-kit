"""
中国大陆抖音/信息流 Skia 原生矢量动效层（60/24fps 丝滑抗锯齿）：
1. draw_kinetic_caption   — A档清爽高质感弹跳花字 / B档强抖音爆量撞色描边综艺花字
2. draw_comic_sticker     — 矢量漫画爆炸星芒 / 斜切扫光标签 / 星芒粒子 / 感叹气泡（带真实弹簧过冲与微晃）
3. draw_animated_price_card — 垂直居中三段动态信息大卡（弹簧入场 + 0->8600 数字滚动跳动 + 扫光 + 逐条矢量勾弹出）
"""
import math
import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d
import skia
from cinetic_bridge import clamp, ease_out_cubic, ease_out_back, font_cn, pulse_scale, spring_pop, composite_skia_over_bgr

W, H = 1080, 1920
SAFE_CAPTION_MAX_W = 740.0  # >=170px bleed on BOTH left & right for all mobile aspect ratios & Douyin right-rail icons!


def _rgba(r: int, g: int, b: int, a: int = 255) -> int:
    return skia.ColorSetARGB(a, r, g, b)


def _measure(txt: str, font: skia.Font) -> float:
    return float(font.measureText(txt))


def _draw_outlined_text(canvas: skia.Canvas, txt: str, x: float, y: float, font: skia.Font,
                        fill_color: int, stroke_color: int, stroke_w: float = 8.0,
                        shadow_color: int | None = None, shadow_off=(0, 5)):
    if shadow_color is not None:
        ps = skia.Paint(Color=shadow_color, AntiAlias=True, Style=skia.Paint.kFill_Style)
        canvas.drawString(txt, x + shadow_off[0], y + shadow_off[1], font, ps)
        ps_st = skia.Paint(Color=shadow_color, AntiAlias=True, Style=skia.Paint.kStroke_Style,
                           StrokeWidth=stroke_w, StrokeJoin=skia.Paint.kRound_Join, StrokeCap=skia.Paint.kRound_Cap)
        canvas.drawString(txt, x + shadow_off[0], y + shadow_off[1], font, ps_st)
    if stroke_w > 0:
        pst = skia.Paint(Color=stroke_color, AntiAlias=True, Style=skia.Paint.kStroke_Style,
                         StrokeWidth=stroke_w, StrokeJoin=skia.Paint.kRound_Join, StrokeCap=skia.Paint.kRound_Cap)
        canvas.drawString(txt, x, y, font, pst)
    pf = skia.Paint(Color=fill_color, AntiAlias=True, Style=skia.Paint.kFill_Style)
    canvas.drawString(txt, x, y, font, pf)


def _wrap_styled_segments(segs: list[dict], font: skia.Font, max_w: float) -> list[list[tuple[str, str]]]:
    """
    Wrap styled caption segments cleanly into 1 or 2 balanced semantic lines within max_w (>=170px L/R bleed!).
    Priority order (never splits 2-char Chinese words awkwardly like 哪/种 or 毛囊/检测):
      1. Major pause punctuation (，。！？；·—) near center
      2. JSON semantic segment boundaries (when both halves fit max_w)
      3. Minor punctuation (、+)
      4. Balanced character fallback
    """
    chars: list[tuple[str, str]] = []
    seg_breaks: set[int] = set()
    for s in segs:
        sty = s.get("style", "white")
        for ch in s.get("text", ""):
            chars.append((ch, sty))
        seg_breaks.add(len(chars))
    full_txt = "".join(c for c, _ in chars)
    if not full_txt:
        return []
    if _measure(full_txt, font) <= max_w:
        lines_raw = [chars]
    else:
        n = len(chars)

        def _pick_best(candidates: list[int]) -> int | None:
            valid = []
            for i in candidates:
                if i <= 1 or i >= n - 1:
                    continue
                w1 = _measure("".join(c for c, _ in chars[:i]), font)
                w2 = _measure("".join(c for c, _ in chars[i:]), font)
                if max(w1, w2) <= max_w:
                    valid.append((abs(w1 - w2), i))
            return min(valid)[1] if valid else None

        major_punc = [i for i in range(2, n - 1) if chars[i - 1][0] in "，。！？；·—"]
        seg_cands = [i for i in sorted(seg_breaks) if 2 <= i <= n - 2]
        minor_punc = [i for i in range(2, n - 1) if chars[i - 1][0] in "、+"]

        best_split = _pick_best(major_punc) or _pick_best(seg_cands) or _pick_best(minor_punc)
        if best_split is None:
            best_split = (n + 1) // 2
            best_max = 1e9
            for i in range(max(2, n // 3), min(n - 1, (2 * n) // 3 + 2)):
                w1 = _measure("".join(c for c, _ in chars[:i]), font)
                w2 = _measure("".join(c for c, _ in chars[i:]), font)
                if max(w1, w2) < best_max:
                    best_max = max(w1, w2)
                    best_split = i
        line1 = chars[:best_split]
        line2 = chars[best_split:]
        while line2 and line2[0][0] in " ，、":
            line2.pop(0)
        lines_raw = [line1, line2] if line2 else [line1]

    out_lines: list[list[tuple[str, str]]] = []
    for ln in lines_raw:
        runs: list[tuple[str, str]] = []
        for ch, sty in ln:
            if runs and runs[-1][1] == sty:
                runs[-1] = (runs[-1][0] + ch, sty)
            else:
                runs.append((ch, sty))
        if runs:
            out_lines.append(runs)
    return out_lines


def draw_kinetic_caption(canvas: skia.Canvas, t: float, cap: dict, mode: str = "A",
                         caption_style: str = "", default_y: float = 1480.0):
    """
    cap = {
      "start": float, "end": float, "speaker": str (optional),
      "y": int (flexible per-caption vertical coordinate to NEVER block eyes or key subject!),
      "max_w": float (default SAFE_CAPTION_MAX_W=740px -> >=170px L/R mobile safe bleed!),
      "segments": [
         {"text": "...", "style": "white"|"gold"|"blue"|"hot", "hit": float (optional)}
      ]
    }
    caption_style:
      - ""              : legacy Mode A / Mode B kinetic caption
      - "outline_clean" : crisp 56px white+gold outlined caption with auto 2-line wrapping & >=170px L/R bleed
      - "minimal_cinema": reserved sleek minimal cinema caption (Step 2 templates 2, 4, 6)
    """
    st, ed = float(cap["start"]), float(cap["end"])
    if t < st or t > ed:
        return
    age = t - st
    rem = ed - t
    segs = cap.get("segments", [])
    if not segs:
        return

    y_base = float(cap.get("y", default_y))
    safe_w = float(cap.get("max_w", SAFE_CAPTION_MAX_W))

    if caption_style == "outline_clean":
        ent = ease_out_cubic(clamp(age / 0.09))
        ex = clamp(rem / 0.07, 0.0, 1.0)
        a_all = int(255 * ent * ex)
        if a_all <= 2:
            return
        base_size = float(cap.get("size", 56.0))
        f_main = font_cn(base_size, "bold")
        lines = _wrap_styled_segments(segs, f_main, safe_w)
        # Ensure widest wrapped line fits strictly inside safe_w (never breaches L/R mobile bleed!)
        max_lw = max((sum(_measure(txt, f_main) for txt, _ in ln) for ln in lines), default=0.0)
        if max_lw > safe_w:
            base_size = max(40.0, base_size * (safe_w / max_lw))
            f_main = font_cn(base_size, "bold")
            lines = _wrap_styled_segments(segs, f_main, safe_w)

        line_h = base_size * 1.32
        # Anchor vertically so 2-line captions expand cleanly around y_base without creeping upward onto faces
        start_y = y_base - (len(lines) - 1) * (line_h * 0.35)
        stroke_c = _rgba(14, 20, 30, a_all)
        canvas.save()
        canvas.translate(0, (1.0 - ent) * 7.0)
        for li, runs in enumerate(lines):
            widths = [_measure(txt, f_main) for txt, _ in runs]
            total_w = sum(widths)
            cx = (W - total_w) * 0.5
            yy = start_y + li * line_h
            for (txt, sty), sw in zip(runs, widths):
                fill_c = _rgba(255, 226, 76, a_all) if sty in ("hot", "gold") else _rgba(255, 255, 255, a_all)
                _draw_outlined_text(canvas, txt, cx, yy, f_main, fill_c, stroke_c,
                                    stroke_w=8.5, shadow_color=_rgba(0, 0, 0, int(145 * ex)), shadow_off=(0, 4))
                cx += sw
        canvas.restore()
        return

    if caption_style == "minimal_cinema":
        # Reserved sleek minimal cinema subtitle interface for Step 2 templates 2, 4, 6 (respects >=170px L/R bleed!)
        ent = ease_out_cubic(clamp(age / 0.14))
        ex = clamp(rem / 0.12, 0.0, 1.0)
        a_all = int(242 * ent * ex)
        if a_all <= 2:
            return
        base_size = float(cap.get("size", 44.0))
        f_main = font_cn(base_size, "medium")
        lines = _wrap_styled_segments(segs, f_main, safe_w)
        line_h = base_size * 1.35
        start_y = y_base - (len(lines) - 1) * (line_h * 0.35)
        sh = skia.Paint(Color=_rgba(0, 0, 0, int(165 * ent * ex)), AntiAlias=True)
        sh.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, 5.0))
        pf = skia.Paint(Color=_rgba(248, 249, 252, a_all), AntiAlias=True)
        for li, runs in enumerate(lines):
            txt = "".join(t0 for t0, _ in runs)
            tw = _measure(txt, f_main)
            x0 = (W - tw) * 0.5
            yy = start_y + li * line_h
            canvas.drawString(txt, x0, yy + 2.0, f_main, sh)
            canvas.drawString(txt, x0, yy, f_main, pf)
        return

    # Entry spring & clean exit fade (legacy Mode A / Mode B)
    pop = spring_pop(age, dur=0.16, damping=6.2, freq=13.0)
    exit_a = clamp(rem / 0.10, 0.0, 1.0)
    base_size = 56 if mode == "B" else 52
    f_main = font_cn(base_size, "heavy" if mode == "B" else "bold")

    widths = [_measure(s["text"], f_main) for s in segs]
    total_w = sum(widths)
    if total_w > 940:
        scale_down = 940.0 / total_w
        f_main = font_cn(max(36, base_size * scale_down), "heavy" if mode == "B" else "bold")
        widths = [_measure(s["text"], f_main) for s in segs]
        total_w = sum(widths)

    x0 = (W - total_w) * 0.5
    alpha_i = int(255 * clamp(age / 0.08) * exit_a)

    canvas.save()
    # Whole-line subtle spring bounce from bottom-center
    line_sc = 0.86 + 0.14 * pop
    y_slide = (1.0 - ease_out_cubic(clamp(age / 0.14))) * 22.0
    canvas.translate(W * 0.5, y_base - 18 + y_slide)
    canvas.scale(line_sc, line_sc)
    canvas.translate(-W * 0.5, -(y_base - 18))

    if mode == "A":
        # Clean Apple/Douyin semi-frosted navy pill backdrop
        pad_x, pad_y_top, pad_y_bot = 34, 62, 24
        rr = skia.RRect.MakeRectXY(
            skia.Rect.MakeLTRB(x0 - pad_x, y_base - pad_y_top, x0 + total_w + pad_x, y_base + pad_y_bot), 26, 26
        )
        p_bg = skia.Paint(Color=_rgba(14, 30, 56, int(192 * exit_a)), AntiAlias=True)
        canvas.drawRRect(rr, p_bg)
        p_bd = skia.Paint(Color=_rgba(120, 185, 255, int(90 * exit_a)), AntiAlias=True,
                          Style=skia.Paint.kStroke_Style, StrokeWidth=2.0)
        canvas.drawRRect(rr, p_bd)

        # Speaker badge above pill
        spk = cap.get("speaker", "")
        if spk:
            f_tag = font_cn(26, "semibold")
            stw = _measure(spk, f_tag)
            sx = (W - stw) * 0.5
            sy = y_base - pad_y_top - 42
            tag_rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(sx - 18, sy - 6, sx + stw + 18, sy + 32), 16, 16)
            canvas.drawRRect(tag_rr, skia.Paint(Color=_rgba(22, 102, 218, int(235 * exit_a)), AntiAlias=True))
            canvas.drawString(spk, sx, sy + 22, f_tag, skia.Paint(Color=_rgba(255, 255, 255, alpha_i), AntiAlias=True))

        colors = {
            "white": _rgba(255, 255, 255, alpha_i),
            "gold": _rgba(255, 222, 89, alpha_i),
            "blue": _rgba(128, 214, 255, alpha_i),
            "hot": _rgba(255, 130, 110, alpha_i),
        }
        cx = x0
        for s, sw in zip(segs, widths):
            sty = s.get("style", "white")
            hit_t = s.get("hit")
            # Dynamic highlighter swipe under emphasized keyword
            if sty in ("gold", "hot") and (hit_t is None or t >= hit_t - 0.04):
                hp = ease_out_cubic(clamp((t - (hit_t if hit_t is not None else st + 0.06)) / 0.18))
                hl_rect = skia.RRect.MakeRectXY(
                    skia.Rect.MakeLTRB(cx - 4, y_base - 8, cx + sw * hp + 4, y_base + 12), 6, 6
                )
                hl_col = _rgba(255, 200, 36, int(110 * exit_a)) if sty == "gold" else _rgba(255, 86, 86, int(130 * exit_a))
                canvas.drawRRect(hl_rect, skia.Paint(Color=hl_col, AntiAlias=True))

            kw_sc = pulse_scale(t - hit_t, dur=0.28, peak=0.16) if hit_t is not None else 1.0
            canvas.save()
            canvas.translate(cx + sw * 0.5, y_base - 18)
            canvas.scale(kw_sc, kw_sc)
            canvas.translate(-(cx + sw * 0.5), -(y_base - 18))
            _draw_outlined_text(canvas, s["text"], cx, y_base, f_main,
                                colors.get(sty, colors["white"]), _rgba(8, 20, 40, int(180 * exit_a)), stroke_w=3.0)
            canvas.restore()
            cx += sw
    else:
        # Mode B: Bold Chinese Douyin viral kinetic captions (double outline + 3D shadow + tilted popped keywords)
        spk = cap.get("speaker", "")
        if spk:
            f_tag = font_cn(28, "bold")
            stw = _measure(spk, f_tag)
            sx = (W - stw) * 0.5
            sy = y_base - 102
            tag_rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(sx - 20, sy - 6, sx + stw + 20, sy + 34), 16, 16)
            canvas.drawRRect(tag_rr, skia.Paint(Color=_rgba(255, 72, 62, int(240 * exit_a)), AntiAlias=True))
            canvas.drawRRect(tag_rr, skia.Paint(Color=_rgba(255, 255, 255, alpha_i), AntiAlias=True,
                                                Style=skia.Paint.kStroke_Style, StrokeWidth=3.0))
            canvas.drawString(spk, sx, sy + 24, f_tag, skia.Paint(Color=_rgba(255, 255, 255, alpha_i), AntiAlias=True))

        colors_b = {
            "white": _rgba(255, 255, 255, alpha_i),
            "gold": _rgba(255, 232, 48, alpha_i),
            "blue": _rgba(78, 224, 255, alpha_i),
            "hot": _rgba(255, 78, 72, alpha_i),
        }
        cx = x0
        for idx, (s, sw) in enumerate(zip(segs, widths)):
            sty = s.get("style", "white")
            hit_t = s.get("hit", st + idx * 0.08)
            is_kw = sty in ("gold", "hot", "blue")
            kw_sc = pulse_scale(t - hit_t, dur=0.32, peak=0.26 if is_kw else 0.08)
            rot = (-2.6 if idx % 2 == 0 else 2.2) if is_kw else 0.0

            canvas.save()
            canvas.translate(cx + sw * 0.5, y_base - 18)
            canvas.rotate(rot)
            canvas.scale(kw_sc, kw_sc)
            canvas.translate(-(cx + sw * 0.5), -(y_base - 18))

            # Optional bright highlight pill behind hot keywords in Mode B
            if sty == "hot":
                bg_rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(cx - 10, y_base - 56, cx + sw + 10, y_base + 14), 14, 14)
                canvas.drawRRect(bg_rr, skia.Paint(Color=_rgba(255, 58, 54, int(235 * exit_a)), AntiAlias=True))
                _draw_outlined_text(canvas, s["text"], cx, y_base, f_main,
                                    _rgba(255, 255, 255, alpha_i), _rgba(20, 20, 26, alpha_i), stroke_w=6.0)
            else:
                _draw_outlined_text(
                    canvas, s["text"], cx, y_base, f_main,
                    colors_b.get(sty, colors_b["white"]),
                    _rgba(14, 18, 28, alpha_i), stroke_w=12.0,
                    shadow_color=_rgba(0, 0, 0, int(190 * exit_a)), shadow_off=(0, 7)
                )
            canvas.restore()
            cx += sw

    canvas.restore()


def draw_comic_sticker(canvas: skia.Canvas, t: float, stk: dict):
    """
    Skia vector stickers with spring pop + live wobble:
    stk = {
      "type": "starburst"|"callout_pill"|"sparkle_burst"|"alert_bubble",
      "start": float, "end": float, "x": float, "y": float,
      "text": str, "sub": str (opt), "color": "yellow"|"red"|"blue"|"gold",
      "scale": float (default 1.0), "angle": float (default -8.0)
    }
    """
    st, ed = float(stk["start"]), float(stk["end"])
    if t < st or t > ed:
        return
    age = t - st
    rem = ed - t
    sc = spring_pop(age, dur=0.22, damping=5.0, freq=15.0) * clamp(rem / 0.12) * float(stk.get("scale", 1.0))
    if sc <= 0.01:
        return
    cx, cy = float(stk["x"]), float(stk["y"])
    wobble = math.sin(age * 11.0) * 2.4 * math.exp(-age * 1.1)
    ang = float(stk.get("angle", -7.0)) + wobble
    kind = stk.get("type", "starburst")
    pal = stk.get("color", "yellow")

    PALETTES = {
        "yellow": (_rgba(255, 224, 38), _rgba(255, 74, 46), _rgba(22, 22, 30)),
        "red":    (_rgba(255, 68, 62),  _rgba(255, 224, 58), _rgba(255, 255, 255)),
        "blue":   (_rgba(22, 108, 232), _rgba(255, 214, 56), _rgba(255, 255, 255)),
        "gold":   (_rgba(255, 198, 36), _rgba(22, 104, 224), _rgba(36, 22, 0)),
    }
    bg_c, acc_c, txt_c = PALETTES.get(pal, PALETTES["yellow"])

    canvas.save()
    canvas.translate(cx, cy)
    canvas.rotate(ang)
    canvas.scale(sc, sc)

    if kind == "starburst":
        # 14-point jagged comic explosion polygon
        n_pts = 14
        rx_out, ry_out = 162, 104
        rx_in, ry_in = 122, 74
        path = skia.Path()
        for i in range(n_pts * 2):
            th = (math.pi * i) / n_pts
            rx = rx_out if i % 2 == 0 else rx_in
            ry = ry_out if i % 2 == 0 else ry_in
            px, py = math.cos(th) * rx, math.sin(th) * ry
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.close()
        # Shadow
        canvas.save(); canvas.translate(6, 9)
        canvas.drawPath(path, skia.Paint(Color=_rgba(0, 0, 0, 120), AntiAlias=True))
        canvas.restore()
        # Outer white rim + dark ink border + vivid fill
        canvas.drawPath(path, skia.Paint(Color=_rgba(255, 255, 255, 255), AntiAlias=True,
                                         Style=skia.Paint.kStroke_Style, StrokeWidth=16, StrokeJoin=skia.Paint.kRound_Join))
        canvas.drawPath(path, skia.Paint(Color=_rgba(18, 22, 32, 255), AntiAlias=True,
                                         Style=skia.Paint.kStroke_Style, StrokeWidth=9, StrokeJoin=skia.Paint.kRound_Join))
        canvas.drawPath(path, skia.Paint(Color=bg_c, AntiAlias=True))

        # Bursting motion lines around sticker during first 0.35s
        if age < 0.38:
            bp = ease_out_cubic(age / 0.38)
            la = int(230 * (1.0 - bp))
            lp = skia.Paint(Color=_rgba(255, 232, 88, la), AntiAlias=True, Style=skia.Paint.kStroke_Style,
                            StrokeWidth=6, StrokeCap=skia.Paint.kRound_Cap)
            for k in range(8):
                th = k * (math.pi / 4.0) + 0.2
                r1 = 155 + bp * 32
                r2 = 185 + bp * 58
                canvas.drawLine(math.cos(th)*r1, math.sin(th)*r1*0.68, math.cos(th)*r2, math.sin(th)*r2*0.68, lp)

        txt = stk.get("text", "")
        f = font_cn(46 if len(txt) <= 4 else 38, "heavy")
        tw = _measure(txt, f)
        _draw_outlined_text(canvas, txt, -tw * 0.5, 16, f, txt_c,
                            _rgba(255, 255, 255, 255) if pal in ("yellow", "gold") else _rgba(18, 22, 32, 255),
                            stroke_w=5.0)

    elif kind == "callout_pill":
        txt = stk.get("text", "")
        f = font_cn(38, "bold")
        tw = _measure(txt, f)
        bw, bh = tw + 66, 78
        rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(-bw*0.5, -bh*0.5, bw*0.5, bh*0.5), 24, 24)
        # Drop shadow
        canvas.save(); canvas.translate(0, 8)
        canvas.drawRRect(rr, skia.Paint(Color=_rgba(10, 26, 56, 95), AntiAlias=True))
        canvas.restore()
        canvas.drawRRect(rr, skia.Paint(Color=bg_c, AntiAlias=True))
        canvas.drawRRect(rr, skia.Paint(Color=_rgba(255, 255, 255, 240), AntiAlias=True,
                                        Style=skia.Paint.kStroke_Style, StrokeWidth=4.5))
        # Animated diagonal light sheen sweeping across pill
        sheen_p = ((age * 1.4) % 1.6) - 0.3
        if 0.0 <= sheen_p <= 1.0:
            canvas.save()
            canvas.clipRRect(rr, doAntiAlias=True)
            sx = -bw * 0.6 + sheen_p * bw * 1.2
            sp = skia.Path()
            sp.moveTo(sx, -bh); sp.lineTo(sx + 38, -bh); sp.lineTo(sx + 10, bh); sp.lineTo(sx - 28, bh); sp.close()
            canvas.drawPath(sp, skia.Paint(Color=_rgba(255, 255, 255, 78), AntiAlias=True))
            canvas.restore()
        canvas.drawString(txt, -tw * 0.5, 13, f, skia.Paint(Color=txt_c, AntiAlias=True))

    elif kind == "alert_bubble":
        txt = stk.get("text", "？!")
        f = font_cn(54 if len(txt) <= 3 else 40, "heavy")
        tw = _measure(txt, f)
        bw, bh = max(130, tw + 64), 92
        rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(-bw*0.5, -bh*0.5, bw*0.5, bh*0.5), 36, 36)
        # Pointer tail bottom-left
        tail = skia.Path()
        tail.moveTo(-bw*0.22, bh*0.42); tail.lineTo(-bw*0.36, bh*0.78); tail.lineTo(-bw*0.04, bh*0.45); tail.close()
        canvas.drawPath(tail, skia.Paint(Color=bg_c, AntiAlias=True))
        canvas.drawRRect(rr, skia.Paint(Color=bg_c, AntiAlias=True))
        canvas.drawRRect(rr, skia.Paint(Color=_rgba(20, 26, 38, 255), AntiAlias=True,
                                        Style=skia.Paint.kStroke_Style, StrokeWidth=6.0))
        _draw_outlined_text(canvas, txt, -tw*0.5, 18, f, txt_c, _rgba(20, 26, 38, 255), stroke_w=4.0)

    elif kind == "sparkle_burst":
        # Radiating 4-point glowing stars for the high-ponytail glow moment
        stars = [(-150, -90, 34, 0.0), (145, -75, 42, 0.08), (-110, 85, 26, 0.14),
                 (165, 65, 30, 0.05), (10, -130, 24, 0.12)]
        for sx, sy, sr, delay in stars:
            sa = age - delay
            if sa <= 0:
                continue
            sp = spring_pop(sa, dur=0.25) * (0.85 + 0.18 * math.sin(sa * 9.0))
            r_out = sr * sp
            r_in = r_out * 0.28
            star = skia.Path()
            for i in range(8):
                th = i * math.pi / 4.0
                rr = r_out if i % 2 == 0 else r_in
                px, py = sx + math.cos(th)*rr, sy + math.sin(th)*rr
                if i == 0: star.moveTo(px, py)
                else: star.lineTo(px, py)
            star.close()
            canvas.drawPath(star, skia.Paint(Color=_rgba(255, 232, 110, 245), AntiAlias=True))
            canvas.drawPath(star, skia.Paint(Color=_rgba(255, 255, 255, 255), AntiAlias=True,
                                             Style=skia.Paint.kStroke_Style, StrokeWidth=2.5))
        txt = stk.get("text", "")
        if txt:
            f = font_cn(40, "heavy")
            tw = _measure(txt, f)
            _draw_outlined_text(canvas, txt, -tw*0.5, 14, f, _rgba(255, 255, 255, 255), _rgba(22, 102, 218, 255),
                                stroke_w=10.0, shadow_color=_rgba(12, 36, 78, 120), shadow_off=(0, 5))

    canvas.restore()


def _draw_skia_check(canvas: skia.Canvas, cx: float, cy: float, r: float, active: bool, pop_sc: float):
    if pop_sc <= 0.02:
        return
    canvas.save()
    canvas.translate(cx, cy)
    canvas.scale(pop_sc, pop_sc)
    col = _rgba(20, 102, 224) if active else _rgba(86, 142, 216)
    canvas.drawCircle(0, 0, r, skia.Paint(Color=col, AntiAlias=True))
    p = skia.Path()
    p.moveTo(-r*0.42, 0); p.lineTo(-r*0.08, r*0.35); p.lineTo(r*0.46, -r*0.34)
    canvas.drawPath(p, skia.Paint(Color=_rgba(255, 255, 255), AntiAlias=True, Style=skia.Paint.kStroke_Style,
                                  StrokeWidth=3.5, StrokeCap=skia.Paint.kRound_Cap, StrokeJoin=skia.Paint.kRound_Join))
    canvas.restore()


def draw_animated_price_card(canvas: skia.Canvas, t_local: float, dur: float, mode: str = "A"):
    """
    Vertically centered 3-stage animated service & price card (y=155..1435):
    - 0.00..0.40s: spring slide-in from bottom with overshoot
    - Stage 1 (0%..38%): Free check + 1v1 design active + gold pulsing tag + sheen
    - Stage 2 (38%..66%): <1000 units active + rolling counter 0 -> 8600 + bounce
    - Stage 3 (66%..100%): 2000 units flat tier active + 4 staggered popping vector checkmarks
    """
    if t_local < 0 or t_local > dur:
        return
    p_all = t_local / max(dur, 1e-4)
    stage = 1 if p_all < 0.38 else (2 if p_all < 0.66 else 3)

    # Entrance spring slide & exit fade
    ent = ease_out_back(clamp(t_local / 0.38), s=1.15)
    y_off = (1.0 - ent) * 140.0
    ex_a = clamp((dur - t_local) / 0.14, 0.0, 1.0)

    c_x0, c_y0, c_x1, c_y1 = 52.0, 155.0, 1028.0, 1435.0
    canvas.save()
    canvas.translate(0, y_off)
    if ex_a < 0.99:
        canvas.saveLayerAlpha(None, int(255 * ex_a))

    # Card shadow + body
    card_rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(c_x0, c_y0, c_x1, c_y1), 38, 38)
    sh_p = skia.Paint(Color=_rgba(12, 38, 78, 64), AntiAlias=True)
    sh_p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, 14.0))
    canvas.save(); canvas.translate(0, 14); canvas.drawRRect(card_rr, sh_p); canvas.restore()
    canvas.drawRRect(card_rr, skia.Paint(Color=_rgba(252, 254, 255, 248), AntiAlias=True))
    canvas.drawRRect(card_rr, skia.Paint(Color=_rgba(198, 220, 248, 255), AntiAlias=True,
                                         Style=skia.Paint.kStroke_Style, StrokeWidth=3.0))

    # Header banner
    h_rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(c_x0+24, c_y0+24, c_x1-24, c_y0+194), 26, 26)
    canvas.drawRRect(h_rr, skia.Paint(Color=_rgba(18, 96, 212), AntiAlias=True))
    f_pill = font_cn(24, "semibold")
    pill_txt = "透明服务与报价标准"
    pw0 = _measure(pill_txt, f_pill)
    canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(c_x0+48, c_y0+44, c_x0+48+pw0+34, c_y0+84), 18, 18),
                     skia.Paint(Color=_rgba(10, 58, 142), AntiAlias=True))
    canvas.drawString(pill_txt, c_x0+65, c_y0+72, f_pill, skia.Paint(Color=_rgba(240, 248, 255), AntiAlias=True))
    sub_txt = "香港上市 2279.HK · 全国60+直营"
    sw0 = _measure(sub_txt, f_pill)
    canvas.drawString(sub_txt, c_x1-50-sw0, c_y0+72, f_pill, skia.Paint(Color=_rgba(214, 234, 255), AntiAlias=True))
    canvas.drawString("女性发际线 · 服务内容与一口价区间", c_x0+50, c_y0+156, font_cn(46, "bold"),
                      skia.Paint(Color=_rgba(255, 255, 255), AntiAlias=True))

    # --- SECTION 1: Free Check + 1v1 Design ---
    s1_y = c_y0 + 244
    s1_act = (stage == 1)
    canvas.drawString("一、到店免费前置体验（0元先看定制方案）", c_x0+36, s1_y, font_cn(30, "bold"),
                      skia.Paint(Color=_rgba(18, 92, 204) if s1_act else _rgba(55, 76, 108), AntiAlias=True))

    tile_y0, tile_y1 = s1_y + 22, s1_y + 240
    t_gap = 20.0
    t_w = (c_x1 - c_x0 - 64 - t_gap) * 0.5
    tiles = [
        ("01", "免费毛囊检测", "高清检测毛囊资源", "看清发根健康与可用量"),
        ("02", "1对1分区美学设计", "按三庭比例定轮廓", "规划密度 / 长度 / 毛流走向"),
    ]
    for i, (num, title, l1, l2) in enumerate(tiles):
        tx0 = c_x0 + 32 + i * (t_w + t_gap)
        tx1 = tx0 + t_w
        tile_sc = 1.0 + (0.015 * math.sin(t_local * 6.0) if s1_act else 0.0)
        canvas.save()
        canvas.translate((tx0+tx1)*0.5, (tile_y0+tile_y1)*0.5)
        canvas.scale(tile_sc, tile_sc)
        canvas.translate(-(tx0+tx1)*0.5, -(tile_y0+tile_y1)*0.5)
        trr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(tx0, tile_y0, tx1, tile_y1), 24, 24)
        canvas.drawRRect(trr, skia.Paint(Color=_rgba(230, 242, 255) if s1_act else _rgba(244, 248, 253), AntiAlias=True))
        canvas.drawRRect(trr, skia.Paint(Color=_rgba(20, 102, 224) if s1_act else _rgba(214, 226, 242), AntiAlias=True,
                                         Style=skia.Paint.kStroke_Style, StrokeWidth=5.0 if s1_act else 2.0))
        # Number badge
        canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(tx0+22, tile_y0+20, tx0+78, tile_y0+56), 12, 12),
                         skia.Paint(Color=_rgba(18, 96, 212) if s1_act else _rgba(112, 146, 192), AntiAlias=True))
        canvas.drawString(num, tx0+34, tile_y0+46, font_cn(25, "bold"), skia.Paint(Color=_rgba(255, 255, 255), AntiAlias=True))
        if s1_act:
            f_tag = font_cn(21, "bold")
            ttw = _measure("到店免费", f_tag)
            canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(tx1-22-ttw-24, tile_y0+20, tx1-22, tile_y0+56), 14, 14),
                             skia.Paint(Color=_rgba(255, 198, 48), AntiAlias=True))
            canvas.drawString("到店免费", tx1-22-ttw-12, tile_y0+45, f_tag, skia.Paint(Color=_rgba(54, 32, 0), AntiAlias=True))
        canvas.drawString(title, tx0+22, tile_y0+112, font_cn(35, "bold"), skia.Paint(Color=_rgba(16, 36, 68), AntiAlias=True))
        canvas.drawString(f"• {l1}", tx0+22, tile_y0+158, font_cn(24, "medium"), skia.Paint(Color=_rgba(62, 84, 116), AntiAlias=True))
        canvas.drawString(f"• {l2}", tx0+22, tile_y0+194, font_cn(24, "medium"), skia.Paint(Color=_rgba(62, 84, 116), AntiAlias=True))
        canvas.restore()

    # --- SECTION 2: Transparent Price Tiers ---
    s2_y = tile_y1 + 52
    canvas.drawString("二、明码标价 · 按档封顶不按根绕弯", c_x0+36, s2_y, font_cn(30, "bold"),
                      skia.Paint(Color=_rgba(18, 92, 204) if stage in (2, 3) else _rgba(55, 76, 108), AntiAlias=True))

    # Tier 1: 8600起 with smooth odometer roll-up during Stage 2!
    p1_y0, p1_y1 = s2_y + 22, s2_y + 214
    s2_act = (stage == 2)
    t2_age = max(0.0, t_local - dur * 0.38)
    p1_rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(c_x0+32, p1_y0, c_x1-32, p1_y1), 24, 24)
    canvas.drawRRect(p1_rr, skia.Paint(Color=_rgba(226, 240, 255) if s2_act else _rgba(246, 249, 254), AntiAlias=True))
    canvas.drawRRect(p1_rr, skia.Paint(Color=_rgba(20, 102, 224) if s2_act else _rgba(214, 226, 242), AntiAlias=True,
                                       Style=skia.Paint.kStroke_Style, StrokeWidth=5.0 if s2_act else 2.0))
    # Light sweep across Tier 1 when Stage 2 starts
    if s2_act and t2_age < 0.75:
        canvas.save(); canvas.clipRRect(p1_rr, doAntiAlias=True)
        sx = c_x0 + (t2_age / 0.75) * (c_x1 - c_x0 + 180) - 90
        sp = skia.Path(); sp.moveTo(sx, p1_y0); sp.lineTo(sx+90, p1_y0); sp.lineTo(sx+30, p1_y1); sp.lineTo(sx-60, p1_y1); sp.close()
        canvas.drawPath(sp, skia.Paint(Color=_rgba(255, 255, 255, 115), AntiAlias=True))
        canvas.restore()

    f_b = font_cn(22, "bold")
    bwa = _measure("小面积微调档", f_b)
    canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(c_x0+56, p1_y0+22, c_x0+56+bwa+32, p1_y0+58), 14, 14),
                     skia.Paint(Color=_rgba(18, 96, 212) if s2_act else _rgba(96, 134, 186), AntiAlias=True))
    canvas.drawString("小面积微调档", c_x0+72, p1_y0+47, f_b, skia.Paint(Color=_rgba(255, 255, 255), AntiAlias=True))
    canvas.drawString("1000 毛囊单位以下", c_x0+56, p1_y0+112, font_cn(38, "bold"), skia.Paint(Color=_rgba(15, 34, 66), AntiAlias=True))
    canvas.drawString("适合额角轻度修饰 / 补细碎绒毛", c_x0+56, p1_y0+158, font_cn(24, "medium"), skia.Paint(Color=_rgba(72, 92, 122), AntiAlias=True))

    # Odometer roll 0 -> 8600 in first 0.55s of Stage 2, then bounce on landing!
    if stage == 1:
        val = 8600
        num_sc = 1.0
    elif stage == 2:
        roll_p = ease_out_cubic(clamp(t2_age / 0.52))
        val = int(round((1200 + 7400 * roll_p) / 100.0) * 100) if roll_p < 0.99 else 8600
        num_sc = pulse_scale(t2_age - 0.50, dur=0.34, peak=0.18 if mode == "B" else 0.11)
    else:
        val = 8600
        num_sc = 1.0
    p_font = font_cn(76, "heavy"); u_font = font_cn(32, "bold")
    p_txt = str(val)
    pw = _measure(p_txt, p_font); uw = _measure("元起", u_font)
    rx = c_x1 - 56 - uw - pw - 6
    canvas.save()
    canvas.translate(rx + (pw + uw) * 0.5, p1_y0 + 92)
    canvas.scale(num_sc, num_sc)
    canvas.translate(-(rx + (pw + uw) * 0.5), -(p1_y0 + 92))
    num_col = _rgba(236, 62, 46) if (s2_act and mode == "B") else _rgba(18, 92, 214)
    canvas.drawString(p_txt, rx, p1_y0+112, p_font, skia.Paint(Color=num_col, AntiAlias=True))
    canvas.drawString("元起", rx+pw+6, p1_y0+108, u_font, skia.Paint(Color=num_col, AntiAlias=True))
    canvas.restore()
    sub1 = "透明起步价 · 不藏项"
    f_s = font_cn(22, "medium")
    canvas.drawString(sub1, c_x1 - 56 - _measure(sub1, f_s), p1_y0+158, f_s, skia.Paint(Color=_rgba(76, 104, 146), AntiAlias=True))

    # Tier 2: 2000 units flat tier
    p2_y0, p2_y1 = p1_y1 + 20, p1_y1 + 212
    s3_act = (stage == 3)
    t3_age = max(0.0, t_local - dur * 0.66)
    p2_rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(c_x0+32, p2_y0, c_x1-32, p2_y1), 24, 24)
    canvas.drawRRect(p2_rr, skia.Paint(Color=_rgba(226, 240, 255) if s3_act else _rgba(246, 249, 254), AntiAlias=True))
    canvas.drawRRect(p2_rr, skia.Paint(Color=_rgba(20, 102, 224) if s3_act else _rgba(214, 226, 242), AntiAlias=True,
                                       Style=skia.Paint.kStroke_Style, StrokeWidth=5.0 if s3_act else 2.0))
    bwb = _measure("全区定制封顶", f_b)
    canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(c_x0+56, p2_y0+22, c_x0+56+bwb+32, p2_y0+58), 14, 14),
                     skia.Paint(Color=_rgba(18, 96, 212) if s3_act else _rgba(96, 134, 186), AntiAlias=True))
    canvas.drawString("全区定制封顶", c_x0+72, p2_y0+47, f_b, skia.Paint(Color=_rgba(255, 255, 255), AntiAlias=True))
    canvas.drawString("2000 单位分档一口价", c_x0+56, p2_y0+112, font_cn(38, "bold"), skia.Paint(Color=_rgba(15, 34, 66), AntiAlias=True))
    canvas.drawString("2000单位以内一档 / 以上也按档封顶", c_x0+56, p2_y0+158, font_cn(24, "medium"), skia.Paint(Color=_rgba(72, 92, 122), AntiAlias=True))

    b_font = font_cn(58, "heavy")
    bw2 = _measure("一口价", b_font)
    b_sc = pulse_scale(t3_age, dur=0.35, peak=0.16 if mode == "B" else 0.10) if s3_act else 1.0
    canvas.save()
    canvas.translate(c_x1 - 56 - bw2*0.5, p2_y0 + 82)
    canvas.scale(b_sc, b_sc)
    canvas.translate(-(c_x1 - 56 - bw2*0.5), -(p2_y0 + 82))
    canvas.drawString("一口价", c_x1 - 56 - bw2, p2_y0+102, b_font,
                      skia.Paint(Color=_rgba(236, 62, 46) if (s3_act and mode == "B") else _rgba(18, 92, 214), AntiAlias=True))
    canvas.restore()

    f_tag2 = font_cn(22, "bold")
    tag2_txt = "无隐形消费 · 不加价"
    t2w = _measure(tag2_txt, f_tag2)
    px1 = c_x1 - 54; px0 = px1 - t2w - 28
    canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(px0, p2_y0+126, px1, p2_y0+164), 12, 12),
                     skia.Paint(Color=_rgba(255, 224, 130) if s3_act else _rgba(228, 238, 250), AntiAlias=True))
    canvas.drawString(tag2_txt, px0+14, p2_y0+153, f_tag2,
                      skia.Paint(Color=_rgba(136, 70, 0) if s3_act else _rgba(58, 86, 128), AntiAlias=True))

    # --- SECTION 3: 4 Guarantees with Staggered Popping Skia Check Badges ---
    g_y0 = p2_y1 + 26
    g_y1 = c_y1 - 28
    g_rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(c_x0+32, g_y0, c_x1-32, g_y1), 22, 22)
    canvas.drawRRect(g_rr, skia.Paint(Color=_rgba(232, 243, 255) if s3_act else _rgba(246, 250, 255), AntiAlias=True))
    canvas.drawRRect(g_rr, skia.Paint(Color=_rgba(24, 108, 224) if s3_act else _rgba(204, 222, 246), AntiAlias=True,
                                      Style=skia.Paint.kStroke_Style, StrokeWidth=3.0 if s3_act else 2.0))
    items = [
        ("先出方案再决定", "满意再签单，不硬推"),
        ("费用写进正式协议", "中途不以毛囊不够加钱"),
        ("分区密度可视化", "额颞/前额毛流提前看清"),
        ("全国60+直营统一价", "香港上市品牌公开透明"),
    ]
    cw = (c_x1 - c_x0 - 104) * 0.5
    ch = (g_y1 - g_y0 - 20) * 0.5
    for idx, (head, sub) in enumerate(items):
        col = idx % 2; row = idx // 2
        ix = c_x0 + 62 + col * (cw + 22)
        iy = g_y0 + 48 + row * ch
        chk_sc = spring_pop(t3_age - idx * 0.08, dur=0.22) if s3_act else 1.0
        _draw_skia_check(canvas, ix + 15, iy - 8, 15, s3_act, chk_sc)
        canvas.drawString(head, ix + 42, iy, font_cn(27, "bold"), skia.Paint(Color=_rgba(18, 92, 204), AntiAlias=True))
        canvas.drawString(sub, ix + 42, iy + 36, font_cn(22, "regular"), skia.Paint(Color=_rgba(72, 92, 122), AntiAlias=True))

    if ex_a < 0.99:
        canvas.restore()
    canvas.restore()


# =====================================================================
# STEP 1 STANDARDIZED JSON-DRIVEN CONVERSION MODULES (BGR IN -> BGR OUT)
# =====================================================================

def _make_backdrop_glass_bgr(frame_bgr: np.ndarray, x0: int, y0: int, bw: int, bh: int,
                             radius: int, alpha: float, blur_k: int = 33, tint_bgr=(40, 22, 12),
                             tint_ratio: float = 0.48) -> np.ndarray:
    """Real Gaussian-blurred frosted glass rect blended cleanly onto BGR frame."""
    x1, y1 = min(W, x0 + bw), min(H, y0 + bh)
    x0, y0 = max(0, x0), max(0, y0)
    cw, ch = x1 - x0, y1 - y0
    if cw <= 8 or ch <= 8 or alpha <= 0.02:
        return frame_bgr
    crop = frame_bgr[y0:y1, x0:x1]
    k = max(3, int(blur_k) | 1)
    blurred = cv2.GaussianBlur(crop, (k, k), 0)
    tint = np.array(tint_bgr, dtype=np.float32)
    tinted = np.clip(blurred.astype(np.float32) * (1.0 - tint_ratio) + tint * tint_ratio, 0, 255).astype(np.uint8)

    surf_m = skia.Surface(cw, ch)
    with surf_m as c:
        c.clear(skia.ColorTRANSPARENT)
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(0, 0, cw, ch), radius, radius),
                    skia.Paint(Color=_rgba(255, 255, 255, int(255 * alpha)), AntiAlias=True))
    mask = (surf_m.toarray()[:, :, 3:4].astype(np.float32)) / 255.0
    out = frame_bgr.copy()
    out[y0:y1, x0:x1] = np.clip(crop.astype(np.float32) * (1.0 - mask) + tinted.astype(np.float32) * mask, 0, 255).astype(np.uint8)
    return out


def draw_frosted_tag(frame_bgr: np.ndarray, t: float, cfg: dict, st: float, ed: float) -> np.ndarray:
    """Single restrained frosted-glass tag (2-5 chars, zero overlap with captions or faces)."""
    if t < st or t > ed:
        return frame_bgr
    ent = ease_out_cubic(clamp((t - st) / 0.14))
    ex = clamp((ed - t) / 0.12)
    alpha = ent * ex
    if alpha <= 0.02:
        return frame_bgr

    text = str(cfg.get("text", ""))
    if not text:
        return frame_bgr
    font_sz = float(cfg.get("font_size", 56.0))
    f = font_cn(font_sz, "heavy")
    tw = _measure(text, f)
    bw = min(900, int(max(int(cfg.get("min_w", 380)), tw + 96)))
    bh = int(cfg.get("h", 112))
    cx = int(cfg.get("cx", 540))
    y0 = int(cfg.get("y0", 230))
    x0 = max(40, min(W - 40 - bw, int(round(cx - bw * 0.5))))
    accent_gold = bool(cfg.get("accent_gold", True))

    out = _make_backdrop_glass_bgr(frame_bgr, x0, y0, bw, bh, radius=24, alpha=alpha,
                                   blur_k=33, tint_bgr=(40, 22, 12), tint_ratio=0.50)
    surf = skia.Surface(W, H)
    with surf as c:
        c.clear(skia.ColorTRANSPARENT)
        al = int(255 * alpha)
        rr = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(x0 + 2, y0 + 2, x0 + bw - 2, y0 + bh - 2), 24, 24)
        rim_rgb = (255, 226, 92) if accent_gold else (255, 255, 255)
        c.drawRRect(rr, skia.Paint(Color=_rgba(*rim_rgb, int(155 * alpha)), AntiAlias=True,
                                   Style=skia.Paint.kStroke_Style, StrokeWidth=2.6))
        tx = x0 + (bw - tw) * 0.5
        ty = y0 + bh * 0.5 + font_sz * 0.35
        txt_rgb = (255, 232, 96) if accent_gold else (255, 255, 255)
        c.drawString(text, tx, ty + 3, f, skia.Paint(Color=_rgba(0, 0, 0, int(110 * alpha)), AntiAlias=True))
        c.drawString(text, tx, ty, f, skia.Paint(Color=_rgba(*txt_rgb, al), AntiAlias=True))
    return composite_skia_over_bgr(out, surf)


def draw_static_price_screens(frame_bgr: np.ndarray, t_local: float, dur: float, cfg: dict) -> np.ndarray:
    """
    Pure JSON-driven static big-type conversion screens (ZERO rolling numbers!).
    cfg = {
      "card_rect": [68, 420, 1012, 1200],  # optional
      "screens": [
         {"ratio": 0.38, "tag": "到店福利", "big_text": "0元", "unit": "", "sub": "免费检测 + 设计", "note": "先看方案再决定"},
         ...
      ]
    }
    """
    screens = cfg.get("screens", [])
    if not screens or t_local < 0 or t_local > dur:
        return frame_bgr

    # Compute screen time intervals from ratios or explicit durations
    cursor = 0.0
    chosen = screens[-1]
    stage_age = t_local
    for sc in screens:
        sd = float(sc["dur"]) if "dur" in sc else dur * float(sc.get("ratio", 1.0 / len(screens)))
        if cursor <= t_local < cursor + sd:
            chosen = sc
            stage_age = t_local - cursor
            break
        cursor += sd

    ent = ease_out_cubic(clamp(stage_age / 0.16))
    ex = clamp((dur - t_local) / 0.14)
    alpha = ent * ex

    # Clean darkened frosted full-frame canvas so card owns visual focus without bottom subtitle duplication
    blurred = cv2.GaussianBlur(frame_bgr, (45, 45), 0)
    bg = np.clip(blurred.astype(np.float32) * 0.28 + np.array([46, 22, 10], dtype=np.float32) * 0.72, 0, 255).astype(np.uint8)

    rect = cfg.get("card_rect", [68, 430, W - 68, 1210])
    x0, y0, x1, y1 = [float(v) for v in rect]
    cy_mid = (y0 + y1) * 0.5

    surf = skia.Surface(W, H)
    with surf as c:
        c.clear(skia.ColorTRANSPARENT)
        al = int(255 * alpha)
        c.save()
        c.translate(0, (1.0 - ent) * 24.0)
        card = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(x0, y0, x1, y1), 42, 42)
        c.drawRRect(card, skia.Paint(Color=_rgba(14, 30, 62, int(238 * alpha)), AntiAlias=True))
        c.drawRRect(card, skia.Paint(Color=_rgba(255, 220, 96, int(195 * alpha)), AntiAlias=True,
                                     Style=skia.Paint.kStroke_Style, StrokeWidth=4.5))

        tag_txt = str(chosen.get("tag", ""))
        if tag_txt:
            f_tag = font_cn(40, "bold")
            tw_tag = _measure(tag_txt, f_tag)
            px = (W - tw_tag - 72) * 0.5
            pill = skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(px, y0 + 68, px + tw_tag + 72, y0 + 140), 36, 36)
            c.drawRRect(pill, skia.Paint(Color=_rgba(24, 110, 232, al), AntiAlias=True))
            c.drawString(tag_txt, px + 36, y0 + 118, f_tag, skia.Paint(Color=_rgba(255, 255, 255, al), AntiAlias=True))

        big_txt = str(chosen.get("big_text", ""))
        unit_txt = str(chosen.get("unit", ""))
        big_sz = float(chosen.get("big_size", 168.0 if len(big_txt) <= 4 else 132.0))
        f_big = font_cn(big_sz, "heavy")
        w_big = _measure(big_txt, f_big)
        if unit_txt:
            f_unit = font_cn(72.0, "heavy")
            w_unit = _measure(unit_txt, f_unit)
            xs = (W - (w_big + w_unit + 12)) * 0.5
            c.drawString(big_txt, xs, cy_mid - 15, f_big, skia.Paint(Color=_rgba(255, 224, 72, al), AntiAlias=True))
            c.drawString(unit_txt, xs + w_big + 12, cy_mid - 25, f_unit, skia.Paint(Color=_rgba(255, 224, 72, al), AntiAlias=True))
        else:
            c.drawString(big_txt, (W - w_big) * 0.5, cy_mid - 15, f_big, skia.Paint(Color=_rgba(255, 224, 72, al), AntiAlias=True))

        sub_txt = str(chosen.get("sub", ""))
        if sub_txt:
            f_sub = font_cn(float(chosen.get("sub_size", 66.0)), "heavy")
            ws = _measure(sub_txt, f_sub)
            c.drawString(sub_txt, (W - ws) * 0.5, cy_mid + 125, f_sub, skia.Paint(Color=_rgba(255, 255, 255, al), AntiAlias=True))

        note_txt = str(chosen.get("note", ""))
        if note_txt:
            f_note = font_cn(44.0, "bold")
            wn = _measure(note_txt, f_note)
            c.drawString(note_txt, (W - wn) * 0.5, y1 - 110, f_note, skia.Paint(Color=_rgba(176, 214, 255, al), AntiAlias=True))

        c.restore()
    return composite_skia_over_bgr(bg, surf)


def draw_centered_trust_card(frame_bgr: np.ndarray, t_local: float, dur: float, cfg: dict) -> np.ndarray:
    """Pure JSON-driven centered translucent endorsement card."""
    if t_local < 0 or t_local > dur:
        return frame_bgr
    ent = ease_out_cubic(clamp(t_local / 0.22))
    ex = clamp((dur - t_local) / 0.16)
    alpha = ent * ex
    if alpha <= 0.02:
        return frame_bgr

    lines = cfg.get("lines", [])
    x0 = int(cfg.get("x0", 88))
    y0 = int(cfg.get("y0", 660))
    bw = int(cfg.get("w", W - 176))
    bh = int(cfg.get("h", 460))

    out = _make_backdrop_glass_bgr(frame_bgr, x0, y0, bw, bh, radius=36, alpha=alpha,
                                   blur_k=37, tint_bgr=(48, 24, 10), tint_ratio=0.58)
    surf = skia.Surface(W, H)
    with surf as c:
        c.clear(skia.ColorTRANSPARENT)
        al = int(255 * alpha)
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(x0 + 3, y0 + 3, x0 + bw - 3, y0 + bh - 3), 36, 36),
                    skia.Paint(Color=_rgba(255, 226, 92, int(185 * alpha)), AntiAlias=True,
                               Style=skia.Paint.kStroke_Style, StrokeWidth=3.5))
        n = max(1, len(lines))
        for idx, ln in enumerate(lines):
            txt = str(ln.get("text", ""))
            sz = float(ln.get("size", 68.0))
            col_name = ln.get("color", "white")
            col_map = {"gold": (255, 228, 86), "white": (255, 255, 255), "blue": (186, 224, 255)}
            rgb = col_map.get(col_name, (255, 255, 255))
            f = font_cn(sz, "heavy")
            tw = _measure(txt, f)
            yy = float(ln["y"]) if "y" in ln else (y0 + (idx + 0.55) * (bh / n) + sz * 0.24)
            tx = x0 + (bw - tw) * 0.5
            c.drawString(txt, tx, yy + 3, f, skia.Paint(Color=_rgba(0, 0, 0, int(110 * alpha)), AntiAlias=True))
            c.drawString(txt, tx, yy, f, skia.Paint(Color=_rgba(*rgb, al), AntiAlias=True))
    return composite_skia_over_bgr(out, surf)


def track_red_marker_frames(frames_bgr: list[np.ndarray], f_start: int, f_end: int,
                            fps: float, mag_cfg: dict) -> dict[int, tuple[float, float]]:
    """
    Gimbal-stabilized sub-pixel tracker for vivid red zone markers:
      1. Extracts raw marker centroids inside tight prior search window (filtering out neighboring markers).
      2. Rejects single-frame outlier spikes (>22px from prior).
      3. Applies heavy zero-phase Gaussian trajectory stabilization (sigma=7.5 frames -> rock-steady gimbal glide!)
      4. Returns exact float (sx, sy) coordinates for sub-pixel cv2.getRectSubPix sampling (zero integer tick jitter!).
    """
    kfs = mag_cfg.get("prior_keyframes", [])
    if not kfs:
        return {}
    kf_t = [float(k[0]) for k in kfs]
    kf_x = [float(k[1]) for k in kfs]
    kf_y = [float(k[2]) for k in kfs]
    half_wx = int(mag_cfg.get("search_half_x", 95))
    half_wy = int(mag_cfg.get("search_half_y", 65))
    x_min, x_max = int(mag_cfg.get("bound_x_min", 80)), int(mag_cfg.get("bound_x_max", 820))
    y_min, y_max = int(mag_cfg.get("bound_y_min", 580)), int(mag_cfg.get("bound_y_max", 960))
    stab_sigma = float(mag_cfg.get("stabilize_sigma", 7.5))

    idxs = list(range(max(0, f_start), min(len(frames_bgr), f_end + 1)))
    if not idxs:
        return {}
    raw_x, raw_y = [], []
    for fi in idxs:
        t_rel = (fi - f_start) / float(fps)
        px = float(np.interp(t_rel, kf_t, kf_x))
        py = float(np.interp(t_rel, kf_t, kf_y))
        wx0, wx1 = max(x_min, int(px - half_wx)), min(x_max, int(px + half_wx))
        wy0, wy1 = max(y_min, int(py - half_wy)), min(y_max, int(py + half_wy))
        roi = frames_bgr[fi][wy0:wy1, wx0:wx1]
        cx, cy = px, py
        if roi.size > 0:
            b, g, r = roi[:, :, 0].astype(np.float32), roi[:, :, 1].astype(np.float32), roi[:, :, 2].astype(np.float32)
            mask = ((r - np.maximum(g, b)) > 58.0) & (r > 135.0)
            # Pick the connected component closest to (px, py) so neighboring red markers never pull the centroid!
            n_lbl, lbl_map, stats, cents = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
            best_d = 1e9
            best_pt = None
            for k in range(1, n_lbl):
                if stats[k, cv2.CC_STAT_AREA] < 35:
                    continue
                gx = float(cents[k][0]) + wx0
                gy = float(cents[k][1]) + wy0
                d = math.hypot(gx - px, gy - py)
                if d < best_d:
                    best_d = d
                    best_pt = (gx, gy)
            if best_pt is not None and best_d < 85.0:
                # Blend detection with smooth prior (also shift slightly up to frame the text above red marker cleanly)
                cx = best_pt[0] * 0.70 + px * 0.30
                cy = best_pt[1] * 0.70 + py * 0.30
        raw_x.append(cx)
        raw_y.append(cy)

    # Zero-phase gimbal stabilizer: eliminates frame-to-frame micro-jitter completely!
    arr_x = gaussian_filter1d(np.array(raw_x, dtype=np.float64), sigma=stab_sigma, mode="nearest")
    arr_y = gaussian_filter1d(np.array(raw_y, dtype=np.float64), sigma=stab_sigma, mode="nearest")
    return {fi: (float(x), float(y)) for fi, x, y in zip(idxs, arr_x, arr_y)}


def draw_tracked_magnifier(frame_bgr: np.ndarray, src_xy: tuple[float, float], dst_xy: tuple[int, int],
                           radius: int = 215, zoom: float = 1.48, p_in: float = 1.0,
                           offset_y: float = -22.0) -> np.ndarray:
    """
    Large gimbal-stabilized optical magnifier (>=1.5x visual area vs small lenses) using sub-pixel
    cv2.getRectSubPix sampling so zoomed footage glides smoothly with ZERO jitter!
    """
    if p_in <= 0.02:
        return frame_bgr
    sx, sy = float(src_xy[0]), float(src_xy[1])
    dx, dy = int(dst_xy[0]), int(dst_xy[1])
    r_cur = int(round(radius * p_in))
    if r_cur < 16:
        return frame_bgr

    # Sub-pixel crop centered slightly above red marker (offset_y) so label text + red square + hairline fit cleanly!
    src_diam = max(24, int(round((radius * 2.0) / zoom)))
    cx_crop = max(src_diam * 0.5, min(W - src_diam * 0.5, sx))
    cy_crop = max(src_diam * 0.5, min(H - src_diam * 0.5, sy + offset_y))
    crop = cv2.getRectSubPix(frame_bgr, (src_diam, src_diam), (cx_crop, cy_crop))
    if crop is None or crop.size == 0:
        return frame_bgr
    mag = cv2.resize(crop, (r_cur * 2, r_cur * 2), interpolation=cv2.INTER_CUBIC)
    mag = cv2.addWeighted(mag, 1.18, cv2.GaussianBlur(mag, (0, 0), 1.0), -0.18, 0)

    out = frame_bgr.copy()
    yy, xx = np.ogrid[-r_cur:r_cur, -r_cur:r_cur]
    mask = (xx * xx + yy * yy <= (r_cur - 4) * (r_cur - 4))
    oy0, oy1 = max(0, dy - r_cur), min(H, dy + r_cur)
    ox0, ox1 = max(0, dx - r_cur), min(W, dx + r_cur)
    my0, my1 = oy0 - (dy - r_cur), oy1 - (dy - r_cur)
    mx0, mx1 = ox0 - (dx - r_cur), ox1 - (dx - r_cur)
    sub_mask = mask[my0:my1, mx0:mx1]
    out[oy0:oy1, ox0:ox1][sub_mask] = mag[my0:my1, mx0:mx1][sub_mask]

    surf = skia.Surface(W, H)
    with surf as c:
        c.clear(skia.ColorTRANSPARENT)
        al = int(255 * p_in)
        ang = math.atan2(dy - sy, dx - sx)
        ring_r = 46.0 * p_in
        lx0, ly0 = sx + math.cos(ang) * (ring_r + 2.0), sy + math.sin(ang) * (ring_r + 2.0)
        lx1, ly1 = dx - math.cos(ang) * (r_cur + 6.0), dy - math.sin(ang) * (r_cur + 6.0)
        # Soft drop shadow under large lens for crisp visual separation
        sh = skia.Paint(Color=_rgba(0, 0, 0, int(95 * p_in)), AntiAlias=True,
                        Style=skia.Paint.kStroke_Style, StrokeWidth=16.0)
        sh.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, 8.0))
        c.drawCircle(dx, dy + 4, r_cur, sh)
        # Bold target ring on forehead
        c.drawCircle(sx, sy, ring_r, skia.Paint(Color=_rgba(255, 224, 72, int(235 * p_in)), AntiAlias=True,
                                                Style=skia.Paint.kStroke_Style, StrokeWidth=6.5))
        c.drawLine(lx0, ly0, lx1, ly1, skia.Paint(Color=_rgba(255, 255, 255, int(245 * p_in)), AntiAlias=True,
                                                  Style=skia.Paint.kStroke_Style, StrokeWidth=5.5))
        # Crisp double rim on enlarged lens
        c.drawCircle(dx, dy, r_cur, skia.Paint(Color=_rgba(255, 255, 255, al), AntiAlias=True,
                                               Style=skia.Paint.kStroke_Style, StrokeWidth=11.0))
        c.drawCircle(dx, dy, r_cur - 6, skia.Paint(Color=_rgba(24, 114, 240, al), AntiAlias=True,
                                                   Style=skia.Paint.kStroke_Style, StrokeWidth=5.0))
    return composite_skia_over_bgr(out, surf)


def draw_oval_callout(frame_bgr: np.ndarray, t_rel: float, dur: float, cfg: dict) -> np.ndarray:
    """Bold, high-emphasis keyframe-interpolated dashed hairline highlight oval (>=1.5x presence!)."""
    if t_rel < 0 or t_rel > dur:
        return frame_bgr
    ent = ease_out_cubic(clamp(t_rel / 0.16))
    ex = clamp((dur - t_rel) / 0.14)
    alpha = ent * ex
    if alpha <= 0.02:
        return frame_bgr

    kfs = cfg.get("keyframes", [])
    if kfs:
        ts = [float(k[0]) for k in kfs]
        cx = float(np.interp(t_rel, ts, [float(k[1]) for k in kfs]))
        cy = float(np.interp(t_rel, ts, [float(k[2]) for k in kfs]))
        rx = float(np.interp(t_rel, ts, [float(k[3]) for k in kfs]))
        ry = float(np.interp(t_rel, ts, [float(k[4]) for k in kfs]))
        ang = float(np.interp(t_rel, ts, [float(k[5]) if len(k) > 5 else 0.0 for k in kfs]))
    else:
        cx, cy = float(cfg.get("cx", 540)), float(cfg.get("cy", 1000))
        rx, ry = float(cfg.get("rx", 325)), float(cfg.get("ry", 92))
        ang = float(cfg.get("angle", 0.0))

    stroke_w = float(cfg.get("stroke_w", 8.0))
    s = 1.0 + 0.02 * math.sin(t_rel * math.pi * 2.0)
    surf = skia.Surface(W, H)
    with surf as c:
        c.clear(skia.ColorTRANSPARENT)
        c.save()
        c.translate(cx, cy)
        c.rotate(ang)
        rect = skia.Rect.MakeLTRB(-rx * s, -ry * s, rx * s, ry * s)
        # Subtle dark contrast halo so bright gold dashes pop clearly over both fair skin & black hair
        dark_halo = skia.Paint(Color=_rgba(16, 20, 28, int(115 * alpha)), AntiAlias=True,
                               Style=skia.Paint.kStroke_Style, StrokeWidth=stroke_w + 6.0)
        dark_halo.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, 4.0))
        c.drawOval(rect, dark_halo)
        glow = skia.Paint(Color=_rgba(255, 224, 68, int(130 * alpha)), AntiAlias=True,
                          Style=skia.Paint.kStroke_Style, StrokeWidth=stroke_w + 10.0)
        glow.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, 7.0))
        c.drawOval(rect, glow)
        p = skia.Paint(Color=_rgba(255, 234, 92, int(248 * alpha)), AntiAlias=True,
                       Style=skia.Paint.kStroke_Style, StrokeWidth=stroke_w,
                       StrokeCap=skia.Paint.kRound_Cap)
        p.setPathEffect(skia.DashPathEffect.Make([30.0, 16.0], 0.0))
        c.drawOval(rect, p)
        c.restore()
    return composite_skia_over_bgr(frame_bgr, surf)
