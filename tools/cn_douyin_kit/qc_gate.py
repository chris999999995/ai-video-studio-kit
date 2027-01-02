"""
自动质检门禁（qc_gate.py · 升级版 v2.3）
- 解耦行业违禁词预设（compliance_profile: "none" | "general_ad" | "medical_hair"），支持项目自定义 banned_words / allow_words 与样片松绑开关 relaxed_sample
- 全量扫描所有可见文字层（captions / stickers / frosted_tags / static_price_screens / centered_trust_cards / cta_buttons）
- FFmpeg blackdetect 自动检测黑帧（严格 0 黑帧）
- 卡片数量限额告警（<= 5 处）+ 卡片与同期可见字幕高度重合告警（防上下复述同一句话）
- 放宽多画幅多帧率校验（默认允许 9:16/16:9 标准分辨率与 23.976–60fps 标准帧率，支持 expected_resolution / expected_fps 显式指定）与响度（-14.0 ± 1.5 LUFS、TP <= -0.8 dBTP）
- 导出 16 帧（4x4）全片验收拼图
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

_HERE = str(pathlib.Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def _get_ffmpeg() -> str:
    if os.environ.get("FFMPEG_BIN") and pathlib.Path(os.environ["FFMPEG_BIN"]).is_file():
        return os.environ["FFMPEG_BIN"]
    ff_dir = os.environ.get("FFMPEG_DIR", "")
    if ff_dir and pathlib.Path(f"{ff_dir}/ffmpeg").is_file():
        return f"{ff_dir}/ffmpeg"
    for cand in ("/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg", shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg"):
        if cand and pathlib.Path(cand).is_file():
            return cand
    try:
        from cinetic_bridge import FFMPEG
        return FFMPEG
    except Exception:
        return "ffmpeg"


COMPLIANCE_PRESETS: dict[str, list[str]] = {
    "medical_hair": [
        "最", "绝对", "绝不", "第一", "唯一", "顶级", "国家级", "效果", "真实", "逼真",
        "精准", "安全", "快速", "术前", "医生", "手术", "医疗", "免费领", "点击获取",
        "大牌", "不脱落", "管几十年", "永久", "根治", "FUE", "微针", "直播",
        "封顶核算", "立即预约",
    ],
    "general_ad": ["国家级", "最高级", "最佳"],
    "none": [],
}

BANNED_WORDS = COMPLIANCE_PRESETS["medical_hair"]

STANDARD_RESOLUTIONS: set[tuple[int, int]] = {
    (1080, 1920), (720, 1280), (2160, 3840),
    (1920, 1080), (1280, 720), (3840, 2160),
}
STANDARD_FPS: tuple[float, ...] = (23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 59.94, 60.0)
FPS_TOLERANCE = 0.25


def _clean_text(s: str) -> str:
    return re.sub(r"[\s·•,，.。!！?？:：;；/\\\-—_+（）()【】\[\]]+", "", s or "")


def _bigram_set(s: str) -> set[str]:
    cs = _clean_text(s)
    if len(cs) < 2:
        return {cs} if cs else set()
    return {cs[i:i + 2] for i in range(len(cs) - 1)}


def _overlap_score(a: str, b: str) -> float:
    ca, cb = _clean_text(a), _clean_text(b)
    if not ca or not cb:
        return 0.0
    if len(ca) >= 2 and ca in cb:
        return 1.0
    ba, bb = _bigram_set(ca), _bigram_set(cb)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / min(len(ba), len(bb))


def collect_all_texts(spec: dict) -> list[tuple[str, str]]:
    """Collect every visible text item from all JSON overlay layers for compliance scanning."""
    texts: list[tuple[str, str]] = []
    for c in spec.get("captions", []):
        texts.append(("caption", "".join(s.get("text", "") for s in c.get("segments", []))))
    for s in spec.get("stickers", []):
        texts.append(("sticker", f"{s.get('text', '')} {s.get('sub', '')}".strip()))
    for ft in spec.get("frosted_tags", []):
        texts.append(("frosted_tag", ft.get("text", "")))
    for psc in spec.get("static_price_screens", []):
        for scr in psc.get("screens", []):
            joined = " ".join(str(scr.get(k, "")) for k in ("tag", "big_text", "unit", "sub", "note") if scr.get(k))
            texts.append(("static_price_screen", joined))
    for tc in spec.get("centered_trust_cards", []):
        joined = " ".join(ln.get("text", "") for ln in tc.get("lines", []))
        texts.append(("centered_trust_card", joined))
    for btn in spec.get("cta_buttons", []):
        texts.append(("cta_button", btn.get("text", "")))
    return texts


def _resolve_compliance_config(spec: dict) -> tuple[str, list[str], list[str], list[str]]:
    """Resolve compliance_profile, active banned words, allow words, and config errors."""
    cfg_errors: list[str] = []
    raw_profile = spec.get("compliance_profile", "none")
    if raw_profile is None:
        raw_profile = "none"
    if isinstance(raw_profile, str) and raw_profile in COMPLIANCE_PRESETS:
        profile = raw_profile
        base_words = list(COMPLIANCE_PRESETS[profile])
    else:
        profile = str(raw_profile)
        base_words = []
        cfg_errors.append(
            f"未知 compliance_profile「{raw_profile}」（可选: {', '.join(COMPLIANCE_PRESETS.keys())}）"
        )

    custom_banned = spec.get("banned_words", [])
    if not isinstance(custom_banned, list) or not all(isinstance(x, str) for x in custom_banned):
        cfg_errors.append("banned_words 应为字符串数组")
        custom_banned = []

    allow_words = spec.get("allow_words", [])
    if not isinstance(allow_words, list) or not all(isinstance(x, str) for x in allow_words):
        cfg_errors.append("allow_words 应为字符串数组")
        allow_words = []

    allow_clean = sorted({w for w in allow_words if w}, key=len, reverse=True)
    allow_set = set(allow_clean)

    seen: set[str] = set()
    active_words: list[str] = []
    for bw in base_words + list(custom_banned):
        if bw and bw not in seen and bw not in allow_set:
            seen.add(bw)
            active_words.append(bw)
    return profile, active_words, allow_clean, cfg_errors


def scan_compliance(spec: dict) -> list[str]:
    _, active_words, allow_clean, _ = _resolve_compliance_config(spec)
    if not active_words:
        return []
    hits = []
    for kind, txt in collect_all_texts(spec):
        masked = txt
        for aw in allow_clean:
            masked = masked.replace(aw, "\x00")
        for bw in active_words:
            if bw in masked:
                hits.append(f"[{kind}] 命中禁用词「{bw}」: {txt}")
    return hits


def _is_suppressed(t_mid: float, sup_ranges: list[tuple[float, float]]) -> bool:
    return any(s <= t_mid <= e for s, e in sup_ranges)


def check_card_discipline(spec: dict, t_map: dict[str, tuple[float, float]] | None = None) -> tuple[int, list[str], list[str]]:
    """
    Check:
      1. Restrained total core card count (frosted_tags + stickers + static_price_screens + centered_trust_cards <= 5)
      2. High text overlap between any visible card and any non-suppressed concurrent caption
    """
    t_map = t_map or {}
    sup_ranges: list[tuple[float, float]] = []
    for r in spec.get("caption_suppress_ranges", []):
        if "seg" in r and r["seg"] in t_map:
            st, ed = t_map[r["seg"]]
            sup_ranges.append((st + float(r.get("start_off", 0.0)), ed + float(r.get("end_off", 0.0))))
        elif "start" in r and "end" in r:
            sup_ranges.append((float(r["start"]), float(r["end"])))

    def _span(item: dict) -> tuple[float, float]:
        if "start" in item and "end" in item:
            return float(item["start"]), float(item["end"])
        if "seg" in item and item["seg"] in t_map:
            st, ed = t_map[item["seg"]]
            return st + float(item.get("start_off", 0.0)), ed + float(item.get("end_off", 0.0))
        return 0.0, 0.0

    cards: list[tuple[str, float, float, str]] = []
    for s in spec.get("stickers", []):
        st, ed = _span(s)
        cards.append(("sticker", st, ed, s.get("text", "")))
    for ft in spec.get("frosted_tags", []):
        st, ed = _span(ft)
        cards.append(("frosted_tag", st, ed, ft.get("text", "")))
    for psc in spec.get("static_price_screens", []):
        st, ed = _span(psc)
        joined = " ".join(
            f"{scr.get('big_text', '')}{scr.get('unit', '')} {scr.get('sub', '')}" for scr in psc.get("screens", [])
        )
        cards.append(("static_price_screen", st, ed, joined))
    for tc in spec.get("centered_trust_cards", []):
        st, ed = _span(tc)
        joined = " ".join(ln.get("text", "") for ln in tc.get("lines", []))
        cards.append(("centered_trust_card", st, ed, joined))

    card_count = len(cards)
    max_cards = int(spec.get("max_core_cards", 5))
    count_warnings = []
    if card_count > max_cards:
        count_warnings.append(f"核心卡片数 {card_count} > 限额 {max_cards}")

    overlap_warnings = []
    captions = spec.get("captions", [])
    for c_kind, cst, ced, c_txt in cards:
        if ced <= cst:
            continue
        for cap in captions:
            pst, ped = float(cap["start"]), float(cap["end"])
            ov_st, ov_ed = max(cst, pst), min(ced, ped)
            if ov_ed - ov_st < 0.25:
                continue
            mid = 0.5 * (ov_st + ov_ed)
            if _is_suppressed(mid, sup_ranges):
                continue
            cap_txt = "".join(x.get("text", "") for x in cap.get("segments", []))
            score = _overlap_score(c_txt, cap_txt)
            if score >= 0.45:
                overlap_warnings.append(
                    f"[{c_kind} {cst:.2f}-{ced:.2f}s] 与同期字幕高度重合 ({score:.2f}): 卡片「{c_txt}」 vs 字幕「{cap_txt}」"
                )
    return card_count, count_warnings, overlap_warnings


def detect_black_frames(mp4_path: pathlib.Path) -> list[dict]:
    r = subprocess.run([
        _get_ffmpeg(), "-xerror", "-i", str(mp4_path),
        "-vf", "blackdetect=d=0.04:pix_th=0.10",
        "-an", "-f", "null", "-"
    ], capture_output=True, text=True)
    r.check_returncode()
    hits = []
    for m in re.finditer(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)", r.stderr):
        hits.append({
            "start": float(m.group(1)),
            "end": float(m.group(2)),
            "duration": float(m.group(3)),
        })
    return hits


def measure_audio_loudness(mp4_path: pathlib.Path) -> dict:
    r = subprocess.run([
        _get_ffmpeg(), "-xerror", "-i", str(mp4_path),
        "-af", "loudnorm=I=-14.0:TP=-1.5:LRA=8:print_format=json",
        "-f", "null", "-"
    ], capture_output=True, text=True)
    r.check_returncode()
    m = re.findall(r"\{[^{}]*input_i[^{}]*\}", r.stderr, re.S)
    if not m:
        return {"input_i": None, "input_tp": None}
    d = json.loads(m[-1])
    return {
        "input_i": float(d["input_i"]),
        "input_tp": float(d["input_tp"]),
        "input_lra": float(d.get("input_lra", 0)),
    }


def export_contact_sheet(mp4_path: pathlib.Path, out_jpg: pathlib.Path, times: list[float] | None = None):
    import cv2
    import numpy as np

    cap = cv2.VideoCapture(str(mp4_path))
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1080)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1920)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    dur = n_frames / fps
    if not times:
        times = [round(dur * (i + 0.5) / 16.0, 2) for i in range(16)]
    thumbs = []
    tw, th = (480, 270) if w > h else (270, 480)
    for ts in times:
        idx = min(n_frames - 1, max(0, int(round(ts * fps))))
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, fr = cap.read()
        if not ok:
            fr = np.zeros((th, tw, 3), dtype=np.uint8)
        else:
            fr = cv2.resize(fr, (tw, th), interpolation=cv2.INTER_AREA)
        cv2.rectangle(fr, (0, 0), (118, 34), (14, 24, 42), -1)
        cv2.putText(fr, f"{ts:05.2f}s", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (255, 230, 80), 2)
        thumbs.append(fr)
    cap.release()
    cols = 4
    rows = (len(thumbs) + cols - 1) // cols
    while len(thumbs) < rows * cols:
        thumbs.append(np.zeros((th, tw, 3), dtype=np.uint8))
    grid = np.vstack([np.hstack(thumbs[r * cols:(r + 1) * cols]) for r in range(rows)])
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_jpg), grid, [int(cv2.IMWRITE_JPEG_QUALITY), 86])


def _parse_expected_resolution(val) -> tuple[int, int] | None:
    if isinstance(val, str):
        m = re.fullmatch(r"\s*(\d+)\s*[xX×]\s*(\d+)\s*", val)
        if m:
            return int(m.group(1)), int(m.group(2))
        return None
    if isinstance(val, (list, tuple)) and len(val) == 2 and all(type(x) is int and x > 0 for x in val):
        return int(val[0]), int(val[1])
    return None


def run_qc(mp4_path: pathlib.Path, spec: dict | None = None, sheet_out: pathlib.Path | None = None,
           sample_times: list[float] | None = None, t_map: dict[str, tuple[float, float]] | None = None) -> dict:
    import cv2

    cap = cv2.VideoCapture(str(mp4_path))
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    raw_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    fps = round(raw_fps, 2)
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    dur = round(n_frames / raw_fps, 2) if raw_fps > 0 else 0.0
    size_mb = round(mp4_path.stat().st_size / (1024 * 1024), 2)

    spec_dict = spec or {}
    loud = measure_audio_loudness(mp4_path)
    black_hits = detect_black_frames(mp4_path)
    checks = check_spec(spec_dict, t_map)
    if sheet_out:
        export_contact_sheet(mp4_path, sheet_out, sample_times)

    exp_res_raw = spec_dict.get("expected_resolution")
    if exp_res_raw is not None:
        parsed_res = _parse_expected_resolution(exp_res_raw)
        res_ok = (parsed_res is not None and (w, h) == parsed_res)
    else:
        res_ok = ((w, h) in STANDARD_RESOLUTIONS)

    exp_fps_raw = spec_dict.get("expected_fps")
    if exp_fps_raw is not None:
        try:
            exp_fps = float(exp_fps_raw)
            fps_ok = (raw_fps > 0 and abs(raw_fps - exp_fps) <= FPS_TOLERANCE)
        except (TypeError, ValueError):
            fps_ok = False
    else:
        fps_ok = (raw_fps > 0 and any(abs(raw_fps - sf) <= FPS_TOLERANCE for sf in STANDARD_FPS))

    lufs_ok = loud["input_i"] is not None and (-15.5 <= loud["input_i"] <= -12.8)
    tp_ok = loud["input_tp"] is not None and (loud["input_tp"] <= -0.8)
    black_ok = (len(black_hits) == 0)
    passed = (res_ok and fps_ok and lufs_ok and tp_ok and black_ok and checks["passed"])

    return {
        **checks, "media_checked": True, "spec_supplied": spec is not None,
        "file": str(mp4_path),
        "passed": passed,
        "resolution": f"{w}x{h}",
        "fps": fps,
        "duration_s": dur,
        "size_mb": size_mb,
        "skin_beauty": spec.get("skin_beauty", "off") if spec else "off",
        "loudness": loud,
        "black_segments": black_hits,
        "contact_sheet": str(sheet_out) if sheet_out else None,
        "media_checks": {
            "resolution_ok": res_ok,
            "fps_ok": fps_ok,
            "lufs_ok": lufs_ok,
            "tp_ok": tp_ok,
            "black_ok": black_ok,
        },
    }


def check_spec(spec, t_map=None):
    from price_checks import check_prices
    result = check_prices(spec, t_map or {})
    count, counts, overlaps = check_card_discipline(spec, t_map)
    profile, _, _, compliance_cfg_errors = _resolve_compliance_config(spec)
    banned = scan_compliance(spec)
    strict = spec.get("strict_cards", False)
    relaxed = spec.get("relaxed_sample", False)
    errors = list(compliance_cfg_errors) + list(result["price_errors"])
    compliance_warnings: list[str] = []
    if type(relaxed) is not bool:
        errors.append("relaxed_sample 应为布尔值")
        errors.extend(banned)
    elif relaxed:
        compliance_warnings = list(banned)
    else:
        errors.extend(banned)
    if type(strict) is not bool:
        errors.append("strict_cards 应为布尔值")
    elif strict:
        errors.extend(counts + overlaps)
    return dict(result, qc_version="2.3", passed=not errors, spec_errors=errors,
                compliance_profile=profile, compliance_warnings=compliance_warnings,
                relaxed_sample=relaxed,
                banned_hits=banned, card_count=count, card_count_warnings=counts,
                overlap_warnings=overlaps, strict_cards=strict)


def add_delivery_options(parser):
    modes = parser.add_mutually_exclusive_group()
    for flag, label in (("--final", "交片"), ("--close", "结案，仅生成回执")):
        modes.add_argument(flag, nargs=4, metavar=("项目", "版本", "复核单", "新目录"),
                           help=f"重新检查已有 MP4 和配置，反馈核对通过后{label}。默认仅预览")


def file_hash(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def timeline_hash(timeline):
    data = json.dumps(timeline, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _finish(mode, inputs, media, spec_file, timeline_file, report):
    project, version, review_path, dest = inputs
    proof, target = pathlib.Path(review_path), pathlib.Path(dest)
    _require(proof.is_file() and not proof.is_symlink() and proof.stat().st_size <= 8388608,
             "缺少有效复核单")
    raw = proof.read_bytes()
    approval = json.loads(raw)
    _require(approval.get("spec_sha256") == report["spec_sha256"], "复核单缺少配置摘要或配置已变")
    if report["timeline"] or "timeline_sha256" in approval:
        _require(approval.get("timeline_sha256") == report["timeline_sha256"], "时间轴未经核对或已变")
    sha = report["sha256"]
    _require(approval.get("sha256") == sha, "复核单与成片不符")
    proof_sha = hashlib.sha256(raw).hexdigest()
    _require(file_hash(media) == sha and file_hash(spec_file) == report["spec_sha256"],
             "技术检查期间成片或配置已变")
    if timeline_file:
        data = json.loads(timeline_file.read_bytes())
        _require(data.get("timeline", data) == report["timeline"], "时间轴已变")
    _require(not target.exists() and not target.is_symlink(), "须指定新目录")
    # review.py checks these digests again before its atomic handoff.
    cmd = shutil.which("content-review") or os.environ.get("CONTENT_REVIEW_BIN", "content-review")
    env = dict(os.environ, CONTENT_REVIEW_EXPECTED_SHA256=sha,
               CONTENT_REVIEW_EXPECTED_PROOF=proof_sha)
    proc = subprocess.run([cmd, mode, project, version, str(media), str(proof), str(target)],
                          env=env, stdout=subprocess.DEVNULL)
    _require(proc.returncode == 0, "反馈核对未通过")
    receipt = target / "receipt.json"
    _require(not target.is_symlink() and not receipt.is_symlink(), "回执路径异常")
    record = json.loads(receipt.read_bytes())
    expected = dict(mode=mode, project=project, version=version, sha256=sha, proof=proof_sha)
    _require(all(record.get(k) == v for k, v in expected.items()), "反馈回执与技术核对不符")
    if mode == "release":
        copy = target / media.name
        _require(not copy.is_symlink() and file_hash(copy) == sha, "交付副本与技术核对不符")
    else:
        _require(set(target.iterdir()) == {receipt}, "结案目录应只有回执")
    report.update(delivery=mode, receipt=str(receipt), feedback_checked=True)


def inspect_existing(args, media, spec_file, timeline_file=None):
    """Both CLIs recheck the actual preview. A saved PASS is never an authorization."""
    requested = args.final or args.close
    report = {"delivery": "blocked" if requested else "preview", "feedback_checked": False,
              "passed": False, "media_checked": False, "spec_supplied": bool(spec_file)}
    try:
        if requested:
            _require(media and spec_file, "交片和结案都需要已有 MP4 和配置")
            _require(media.is_file() and not media.is_symlink() and media.suffix.lower() == ".mp4",
                     "请提供 MP4 原件")
            with media.open("rb") as stream:
                _require(stream.read(12)[4:8] == b"ftyp", "MP4 文件头异常")
            _require(spec_file.is_file() and not spec_file.is_symlink(), "请提供配置原件")
            companion = media.with_suffix(".qc.json")
            if not timeline_file and companion.is_file():
                timeline_file = companion
        spec = None
        if spec_file:
            raw = spec_file.read_bytes()
            spec = json.loads(raw)
            report["spec_sha256"] = hashlib.sha256(raw).hexdigest()
        if media:
            report["sha256"] = file_hash(media)
        data = json.loads(timeline_file.read_bytes()) if timeline_file else {}
        timeline = data.get("timeline", data)
        if requested:
            _require(isinstance(spec, dict) and spec, "配置内容为空或无效")
            _require(isinstance(timeline, dict), "时间轴无效")
            for key in ("stickers", "frosted_tags", "static_price_screens", "centered_trust_cards",
                        "caption_suppress_ranges"):
                for entry in spec.get(key, []):
                    if "seg" in entry and not ("start" in entry and "end" in entry):
                        _require(entry["seg"] in timeline, "缺少引用段时间轴")
            for k in ("sha256", "spec_sha256"):
                _require(k not in data or data[k] == report[k], "原报告与本次输入不符")
        report.update(timeline=timeline, timeline_sha256=timeline_hash(timeline))
        report.update(run_qc(media, spec, t_map=timeline) if media else check_spec(spec, timeline))
        if media and (requested or (spec or {}).get("check_edit")):
            from edit_integrity import inspect_edit
            integrity = inspect_edit(_get_ffmpeg(), media, spec or {})
            report["edit_integrity"] = integrity
            if integrity["errors"]:
                report["passed"] = False
        report["technical_passed"] = report["passed"]
        if not report["passed"]:
            return 1
        if requested:
            _require(report["media_checked"] and report["spec_supplied"] and report["duration_s"] > 0,
                     "缺少完整技术检查")
            _finish("release" if args.final else "close", requested, media, spec_file, timeline_file, report)
        return 0
    except Exception as exc:
        report["passed"] = False
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        print("检查中止 · " + reason, file=sys.stderr)
        return 2
    finally:
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="默认只读复核配置或已有成片，JSON 输出到标准输出",
                                     allow_abbrev=False)
    parser.add_argument("--spec", type=pathlib.Path)
    parser.add_argument("--timeline", type=pathlib.Path, help="原 QC 报告或段时间映射")
    parser.add_argument("--mp4", type=pathlib.Path)
    add_delivery_options(parser)
    args = parser.parse_args()
    if not args.mp4 and not args.spec:
        parser.error("至少提供 --mp4 或 --spec")
    raise SystemExit(inspect_existing(args, args.mp4, args.spec, args.timeline))
