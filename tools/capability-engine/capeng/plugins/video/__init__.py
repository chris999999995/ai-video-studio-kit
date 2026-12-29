"""模块 B：视频自动装配。

一条素材 → 探测 → 转写（词级时间戳）→ 字幕条 → 测响度 → 每种尺寸：画幅 + 烧字幕/标题 + 响度统一 → 复测 → 成品包。
预留（今天不做）：去静音切点、口播+录屏画中画、B-roll 插入。
"""
from __future__ import annotations

import json
from collections import OrderedDict

from capeng.adapters import ffmpeg as ffm
from capeng.adapters.asr import get_asr
from capeng.core.config import ConfigError, resolve_input
from capeng.core.job import Job, make_job_id
from capeng.core.package import write_product
from capeng.core.registry import Plugin, register
from capeng.core.util import now
from capeng.plugins.video.subtitles import build_cues, write_ass, write_srt


def _frame_filter(meta: dict, w: int, h: int, fit: str) -> tuple[str, str]:
    src_ar, dst_ar = meta["width"] / meta["height"], w / h
    mode = fit if fit in ("cover", "blur") else ("cover" if abs(src_ar - dst_ar) / dst_ar < 0.12 else "blur")
    if mode == "cover":
        return mode, (f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
                      f"crop={w}:{h},setsar=1[base]")
    return mode, (f"[0:v]split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                  f"boxblur=24:2,eq=brightness=-0.08[bg];[b]scale={w}:{h}:force_original_aspect_ratio=decrease:"
                  f"flags=lanczos[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]")


@register("video.assemble")
class VideoPlugin(Plugin):
    def run(self, run, input: str, title: str | None = None, job_id: str | None = None,
            fit: str | None = None, targets: list[str] | None = None) -> dict:
        vcfg = self.line.get("video")
        if not vcfg:
            raise ConfigError(f"业务线 {self.line['key']} 没有 video 配置")
        src = resolve_input(input)
        if not src.exists():
            raise ConfigError(f"素材不存在：{src}，请检查执行环境能否读取该路径")
        targets = targets or vcfg["targets"]
        groups: "OrderedDict[tuple[int, int], dict]" = OrderedDict()
        for p in targets:
            spec = self.platforms["platforms"].get(p)
            if not spec or spec.get("kind") != "video":
                raise ConfigError(f"平台 {p} 不是视频规格，检查 config/platforms.yaml")
            g = groups.setdefault(tuple(spec["size"]), {"platforms": [], "safe": {"top": 0, "bottom": 0}})
            g["platforms"].append(p)
            for k in ("top", "bottom"):
                g["safe"][k] = max(g["safe"][k], int((spec.get("safe") or {}).get(k, 0)))

        st = self.settings
        lang = self.line.get("lang")
        sub_cfg = vcfg.get("subtitle") or {}
        title_cfg = vcfg.get("title") or {}
        title = title or title_cfg.get("default")
        fit = fit or vcfg.get("fit", "auto")
        loud = st.get("loudness") or {}
        I, TP, LRA = loud.get("I", -14), loud.get("TP", -1.5), loud.get("LRA", 11)
        run.tool("ffmpeg", ffm.version(st))

        with run.step("probe"):
            meta = ffm.probe(st, src)
        jid = job_id or make_job_id(st.output_root / "products", self.line["code"], f"{now():%Y%m%d}")
        job = Job(job_id=jid, line=self.line["key"], pipeline=self.pipeline,
                  inputs={"source": str(src), "title": title}, targets=targets,
                  params={"rights": "待填", "ai_generated": "待填", "disclosure": "待填"},
                  note=run.note, tags=run.tags)

        cues, lm, transcript = [], None, None
        if meta["has_audio"]:
            wav = run.dir / "audio16k.wav"
            with run.step("extract_audio"):
                ffm.run(st, ["-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
            asr = get_asr(st)
            run.tool("asr", asr.version())
            with run.step("transcribe", seconds_audio=round(meta["duration"], 2)):
                transcript = asr.transcribe(wav, language=lang, prompt=vcfg.get("asr_prompt"))
            tp = run.dir / "transcript.json"
            tp.write_text(json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8")
            run.byproduct(tp, "transcript", jid)
            with run.step("cues"):
                cues = build_cues(transcript, sub_cfg, lang)
                srt = run.dir / "subtitles.srt"
                write_srt(srt, cues, lang)
                run.byproduct(srt, "subtitle_srt", jid)
            with run.step("loudness_measure"):
                lm = ffm.measure_loudnorm(st, src, I, TP, LRA)
            wav.unlink(missing_ok=True)

        vcodec = st.get("video") or {}
        fontsdir = vcodec.get("fontsdir", "/System/Library/Fonts")
        variants, checks = [], {}
        for (w, h), g in groups.items():
            ass = run.dir / f"sub_{w}x{h}.ass"
            write_ass(ass, cues, w, h, g["safe"], sub_cfg, title_cfg, title, meta["duration"], lang)
            run.byproduct(ass, "subtitle_ass", jid)
            mode, frame = _frame_filter(meta, w, h, fit)
            graph = f"{frame};[base]subtitles={ass.name}:fontsdir={fontsdir}[v]"
            out = run.dir / f"{jid}_{w}x{h}.mp4"
            args = ["-i", str(src), "-filter_complex", graph, "-map", "[v]"]
            if meta["has_audio"]:
                af = (f"loudnorm=I={I}:TP={TP}:LRA={LRA}:measured_I={lm['input_i']}:measured_TP={lm['input_tp']}:"
                      f"measured_LRA={lm['input_lra']}:measured_thresh={lm['input_thresh']}:"
                      f"offset={lm['target_offset']}:linear=true,aresample=48000")
                args += ["-map", "0:a:0", "-af", af, "-c:a", "aac", "-b:a", vcodec.get("audio_bitrate", "192k"), "-ac", "2"]
            else:
                args += ["-an"]
            args += ["-c:v", "libx264", "-preset", vcodec.get("preset", "medium"), "-crf", str(vcodec.get("crf", 20)),
                     "-pix_fmt", "yuv420p", "-movflags", "+faststart", out.name]
            with run.step(f"render:{w}x{h}", fit=mode):
                ffm.run(st, args, cwd=run.dir)
            with run.step(f"verify:{w}x{h}"):
                pm = ffm.probe(st, out)
                if (pm["width"], pm["height"]) != (w, h):
                    raise RuntimeError(f"{out.name} 尺寸 {pm['width']}x{pm['height']} 不对")
                lufs = ffm.integrated_lufs(st, out) if meta["has_audio"] else None
            checks[f"{w}x{h}"] = {"width": w, "height": h, "duration": round(pm["duration"], 3),
                                  "lufs": lufs, "fit": mode}
            variants.append({"file": out, "name": f"{w}x{h}.mp4", "platforms": g["platforms"],
                             "spec": {"w": w, "h": h, "safe": g["safe"]},
                             "meta": {"lufs": lufs, "duration": round(pm["duration"], 3), "fit": mode}})

        with run.step("cover"):
            first = variants[0]["file"]
            cover = run.dir / "cover.jpg"
            ffm.run(st, ["-ss", f"{min(1.0, meta['duration'] / 2):.2f}", "-i", str(first), "-frames:v", "1", "-q:v", "3", str(cover)])
            variants.append({"file": cover, "name": "cover.jpg", "platforms": [], "spec": {}, "meta": {"kind": "cover"}})

        excerpt = "".join(s["text"] for s in (transcript or {}).get("segments", []))[:120]
        with run.step("package"):
            pdir = write_product(st, run, job, variants, checks=checks, extra={
                "source_meta": meta, "loudness_target": {"I": I, "TP": TP, "LRA": LRA},
                "loudness_source": float(lm["input_i"]) if lm else None,
                "subtitle_cues": len(cues), "transcript_excerpt": excerpt,
            })
        return {"products": [{"job_id": jid, "dir": str(pdir), "files": len(variants)}],
                "cues": len(cues), "checks": checks, "source": meta,
                "loudness_source": float(lm["input_i"]) if lm else None}
