"""L2 时间轴装配。"""
from __future__ import annotations

import json
import os
import shutil
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from capeng.adapters import chrome, ffmpeg as ffm
from capeng.core.config import resolve_input
from capeng.core.job import Job
from capeng.core.package import write_product
from capeng.core.registry import Plugin, register
from capeng.core.runner import execute
from capeng.core.util import CmdError, write_json

from capeng.plugins.video import subtitles as subtitle_module
from . import cache as cache_module
from . import media, speech, timeline as timeline_module
from .cache import Cache, digest


def register_cli(subparsers) -> None:
    l2 = subparsers.add_parser("l2", help="模块 D：L2 装配").add_subparsers(dest="action", required=True)
    build = l2.add_parser("build", help="固定镜头槽 → 短片与运行证据")
    build.add_argument("--timeline", type=Path, required=True)
    build.add_argument("--output", type=Path)
    build.add_argument("--locale", choices=timeline_module.LOCALES)
    build.add_argument("--note", help="备注（写进 run.json 和副产品索引）")
    build.add_argument("--tag", action="append", default=[], help="标签，可重复；以后按标签导出素材")
    build.add_argument("--json", action="store_true", help="输出 JSON")
    build.set_defaults(fn=command)


def command(args) -> int:
    res = execute("l2.build", None, {
        "timeline": args.timeline, "locale": args.locale, "output": args.output,
    }, note=args.note, tags=args.tag)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, default=str))
    else:
        print(f"成片 {res['output']}\n运行记录 {res['run_dir']}/run.json\n"
              f"重做 {res['rebuilt']}，TTS {res['tts_calls']} 次")
        if res.get("custom_captions"):
            print("独立字幕，改台词后请核对：" + "、".join(res["custom_captions"]))
    return 0


def setting_path(settings, key: str) -> Path:
    configured = settings.get(f"l2.{key}")
    if not configured:
        raise CmdError(f"config/engine.yaml 缺少 l2.{key}")
    return Path(configured).expanduser().resolve()


def model_status(settings) -> str:
    model = setting_path(settings, "model")
    voices = settings.get("l2.voices")
    files = [model / "config.json", model / "kokoro-v1_0.safetensors"]
    files.extend(model / "voices" / f"{entry['voice']}.safetensors" for entry in voices.values())
    for path in files:
        if not path.is_file() or not path.stat().st_size:
            raise CmdError(f"缺少 Kokoro 文件：{path}")
    return str(model)


def hyperframes_cli(settings) -> Path:
    cli = setting_path(settings, "hyperframes_runtime") / "node_modules/.bin/hyperframes"
    if not os.access(cli, os.X_OK) or shutil.which("node") is None:
        raise CmdError(f"需要 Node.js 并在 {cli.parents[2]} 执行 npm ci")
    return cli


def hyperframes_version(settings) -> str:
    cli = hyperframes_cli(settings)
    pkg = cli.parents[1] / "hyperframes/package.json"
    return json.loads(pkg.read_text(encoding="utf-8"))["version"]


def espeak_status(language: str, text: str) -> str:
    from misaki import espeak  # 加载随依赖安装的 espeak 库及语言数据

    if not espeak.EspeakG2P(language=language)(text)[0].strip():
        raise CmdError(f"espeak 无法生成 {language} 音素")
    return f"espeak-ng {language} 就绪"


def doctor_checks(settings) -> list:
    return [
        ("l2_kokoro", lambda: model_status(settings)),
        ("l2_hyperframes", lambda: hyperframes_version(settings)),
        ("l2_chrome", lambda: chrome.version(settings)),
        ("l2_espeak_fr", lambda: espeak_status("fr-fr", "Bonjour")),
        ("l2_espeak_es", lambda: espeak_status("es", "Hola")),
    ]


def renderer_env(settings) -> dict[str, str]:
    root = setting_path(settings, "hyperframes_config")
    root.mkdir(parents=True, exist_ok=True)
    temp = root / "tmp"
    temp.mkdir(exist_ok=True)
    config = root / "config.json"
    data = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    if data.get("telemetryEnabled") is not False:
        write_json(config, {**data, "telemetryEnabled": False})
    return {
        **os.environ,
        "TMPDIR": str(temp), "XDG_CACHE_HOME": str(root), "XDG_CONFIG_HOME": str(root),
        "HYPERFRAMES_CACHE": str(root), "HYPERFRAMES_BROWSER_PATH": chrome.chrome_bin(settings),
        "HYPERFRAMES_CONFIG_DIR": str(root), "HYPERFRAMES_NO_UPDATE_CHECK": "1",
        "HYPERFRAMES_NO_AUTO_INSTALL": "1", "HYPERFRAMES_RENDER_LOCK": "off",
        "HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1",
    }


def build_artifacts(settings, plan: dict, cache: Cache, record: dict, run) -> tuple[dict, list[dict], list[dict]]:
    spec = plan["spec"]
    shots = plan["shots"]
    video_engine = ffm.version(settings)
    run.tool("ffmpeg", video_engine)
    sources = {shot["source"] for shot in shots.values()}
    source_hashes = {source: digest(source) for source in sources}
    if any(shot["protected"] and not ffm.probe(settings, shot["source"])["has_audio"]
           for shot in shots.values()):
        raise CmdError("保护区的素材需要原声")
    bases = {}
    for ident, shot in shots.items():
        key = [video_engine, spec, source_hashes[shot["source"]], shot["in"], shot["out"], shot["fit"]]
        bases[ident] = cache.get("base", ident, key, ".mov",
                                 lambda dst: media.normalize(settings, dst, shot, spec))

    synthesizer = speech.Kokoro(setting_path(settings, "model"), record)
    if plan["vo"]:
        for package in ("mlx", "mlx-audio", "misaki"):
            run.tool(package, version(package))
    cues = []
    for ident, line in plan["vo"].items():
        key = [synthesizer.key(line["voice"]), line["lang"], line["voice"], line["text"], line["speed"]]
        wav = cache.get("wav", ident, key, ".wav", lambda dst: synthesizer.write(line, dst))
        cues.append(speech.schedule(line, wav, shots[line["shot"]], spec[2]))
    cues.sort(key=lambda cue: (cue["shot_start"], cue["start"]))
    for previous, current in zip(cues, cues[1:]):
        if previous["shot"] == current["shot"] and previous["end"] > current["start"]:
            raise CmdError(f"{previous['id']} 与 {current['id']} 的配音重叠")
    for cue in cues:
        cue["subtitle"] = cache.get("subtitle", cue["id"],
                                    [cue["caption"], cue["start"], cue["end"]], ".srt",
                                    lambda dst: media.subtitles(dst, [cue]))
    record["cues"] = cues

    placed = {ident: [] for ident in shots}
    if plan["layers"]:
        cli = hyperframes_cli(settings)
        hf_version = hyperframes_version(settings)
        chrome_version = chrome.version(settings)
        run.tool("hyperframes", hf_version)
        run.tool("chrome", chrome_version)
        env = renderer_env(settings)
        layer_engine = [hf_version, chrome_version, video_engine]
        for ident, layer in plan["layers"].items():
            template = media.TEMPLATES[layer["template"]]
            key = [layer_engine, spec[:2], digest(template), layer["data"]]
            visual = cache.get("layer", ident, key, ".mov",
                               lambda dst: media.render_layer(dst, cli, env, spec, template, layer["data"]))
            for placement in layer["placements"]:
                placed[placement["shot"]].append({**placement, **visual})

    clips = []
    for ident in shots:
        layers = placed[ident]
        local_cues = [cue for cue in cues if cue["shot"] == ident]
        key = [video_engine, bases[ident]["sha256"],
               [[x["sha256"], x["start"], x["end"]] for x in layers],
               [x["subtitle"]["sha256"] for x in local_cues]]
        clips.append(cache.get("composition", ident, key, ".mp4",
                               lambda dst: media.compose(settings, dst, bases[ident], layers, local_cues)))
    return bases, cues, clips


@register("l2.build")
class L2Build(Plugin):
    def run(self, run, timeline: Path, locale: str | None, output: Path | None) -> dict:
        settings = self.settings
        source = resolve_input(timeline)
        output = output.expanduser().resolve() if output is not None else None
        namespace = "".join(digest(Path(file)) for file in
                            (__file__, media.__file__, timeline_module.__file__, speech.__file__,
                             cache_module.__file__, subtitle_module.__file__, ffm.__file__))
        cwd = run.dir
        try:
            with run.step("timeline") as rec:
                snapshot = cwd / "timeline.json"
                snapshot.write_bytes(source.read_bytes())
                plan = timeline_module.read(snapshot, source.parent, settings.get("l2.voices"), locale)
                rec.update(frames=plan["frames"], locale=plan["locale"], custom_captions=plan["custom_captions"])
                if output is not None and (output.suffix.lower() != ".mp4" or output == source
                                           or output in {shot["source"] for shot in plan["shots"].values()}):
                    raise CmdError("--output 须为 .mp4，且不能覆盖时间轴或源素材")
                run.byproduct(snapshot, "l2-timeline")
            with run.step("artifacts", tts_calls=0, components=[]) as record:
                override = os.environ.get("CE_L2_CACHE")
                root = Path(override).expanduser().resolve() if override else setting_path(settings, "cache")
                cache = Cache(root, namespace, record["components"])
                try:
                    bases, cues, clips = build_artifacts(settings, plan, cache, record, run)
                finally:
                    record["rebuilt"] = {kind: sum(r["kind"] == kind and r["status"] == "rebuilt"
                                                   for r in record["components"])
                                         for kind in ("base", "wav", "subtitle", "layer", "composition")}
            with run.step("assemble") as rec:
                captions = cwd / "captions.srt"
                media.subtitles(captions, cues, absolute=True)
                media.audio(settings, cwd, plan["shots"], bases, cues, plan["spec"][2],
                            plan["bgm"]["gain_db"], plan["duck_original"])
                staged, stats = media.finish(settings, cwd, clips, settings.get("loudness"))
                rec.update(probe=stats, output_sha256=digest(staged))
                run.byproduct(captions, "l2-captions")
                for stem in sorted(cwd.glob("*.wav")):
                    run.byproduct(stem, "l2-stem")
            with run.step("package") as rec:
                language = plan["locale"]
                filename = f"{source.stem}-{language}.mp4" if language else f"{source.stem}.mp4"
                job = Job(job_id=f"CNT-L2-{run.run_id.replace('-l2-build-', '-')}",
                          line="l2", pipeline=self.pipeline, inputs={"timeline": str(source)},
                          targets=[], params={"ai_generated": bool(cues)})
                package = write_product(settings, run, job,
                                        [{"file": staged, "name": filename, "spec": stats,
                                          "meta": {"locale": language}}],
                                        checks={"frames": plan["frames"], "probe": stats})
                final = package / "variants" / filename
                if output is not None and output != final:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with TemporaryDirectory(dir=output.parent, prefix=".l2-export-") as temp:
                        pending = Path(temp) / filename
                        shutil.copyfile(final, pending)
                        pending.replace(output)
                rec.update(output=str(output or final), product=str(package))
        except (OSError, ValueError, KeyError, TypeError, CmdError) as exc:
            raise CmdError(f"{exc}\n运行记录：{cwd / 'run.json'}") from exc
        return {"output": str(output or final), "custom_captions": plan["custom_captions"],
                "rebuilt": record["rebuilt"], "tts_calls": record["tts_calls"]}
