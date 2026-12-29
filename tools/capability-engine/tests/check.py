"""smoke.sh 的断言。用法：python tests/check.py <检查名> <json 文件> [参数...]，失败退出码 1。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image


def fail(msg: str) -> None:
    print(f"  ✗ {msg}")
    sys.exit(1)


def ok(msg: str) -> None:
    print(f"  ✓ {msg}")


def load(p: str) -> dict:
    return json.loads(Path(p).read_text(encoding="utf-8").strip().splitlines()[-1])


def manifest(job_dir: str) -> dict:
    return json.loads((Path(job_dir) / "manifest.json").read_text(encoding="utf-8"))


def check_run(res: dict, need_steps: bool = True) -> None:
    run = json.loads((Path(res["run_dir"]) / "run.json").read_text(encoding="utf-8"))
    if run["status"] != "ok" or (need_steps and not run["steps"]):
        fail("run.json 状态或步骤缺失")
    if "note" not in run or "tags" not in run:
        fail("run.json 缺 note / tags 字段")
    ok(f"run.json 完整：{len(run['steps'])} 个步骤，备注={run['note']!r}，标签={run['tags']}")


def cards(res: dict, expect_products: str, expect_cards: str, w: str, h: str) -> None:
    if len(res["products"]) != int(expect_products):
        fail(f"成品包 {len(res['products'])} 个，应为 {expect_products}")
    if res["cards"] != int(expect_cards):
        fail(f"图卡 {res['cards']} 张，应为 {expect_cards}")
    for p in res["products"]:
        m = manifest(p["dir"])
        for v in m["variants"]:
            f = Path(p["dir"]) / v["path"]
            with Image.open(f) as im:
                if im.size != (int(w), int(h)):
                    fail(f"{f.name} 尺寸 {im.size}")
        if not m["platform_map"]:
            fail(f"{p['job_id']} 没有平台映射")
    ok(f"{expect_products} 个成品包、{expect_cards} 张图卡，尺寸 {w}x{h}，平台映射齐全")
    check_run(res)


def platform_pages(res: dict, platform: str, n: str) -> None:
    for p in res["products"]:
        got = len(manifest(p["dir"])["platform_map"].get(platform, []))
        if got != int(n):
            fail(f"{p['job_id']} 的 {platform} 配图 {got} 张，应为 {n}")
    ok(f"按配置 {platform} 每场只配 {n} 张")


def video(res: dict, sizes: str, target: str, tol: str) -> None:
    want = sizes.split(",")
    got = list(res["checks"].keys())
    if got != want:
        fail(f"规格 {got}，应为 {want}")
    for k, c in res["checks"].items():
        if c["lufs"] is None or abs(c["lufs"] - float(target)) > float(tol):
            fail(f"{k} 响度 {c['lufs']} LUFS，超出 {target}±{tol}")
    if res["cues"] < 1:
        fail("没有生成字幕")
    m = manifest(res["products"][0]["dir"])
    for v in m["variants"]:
        if not (Path(res["products"][0]["dir"]) / v["path"]).exists():
            fail(f"成品文件缺失 {v['path']}")
    ok(f"规格 {','.join(want)}；响度 " + "，".join(f"{k}={c['lufs']}" for k, c in res["checks"].items())
       + f"（源 {res['loudness_source']}）；字幕 {res['cues']} 条")
    check_run(res)


def patrol(res: dict, expect: str) -> None:
    allowed = {"visible", "not_found", "blocked", "failed", "unknown"}
    if res["due"] != int(expect):
        fail(f"到期 {res['due']} 个，应为 {expect}")
    for r in res["results"]:
        if r["verdict_key"] not in allowed:
            fail(f"非法初判 {r['verdict_key']}")
        if r["verdict_key"] != "failed" and not (r["screenshot"] and Path(r["screenshot"]).exists()):
            fail(f"{r['account_id']} 缺截图")
    ok(f"巡检 {res['due']} 个号：" + ("；".join(f"{r['account_id']}={r['verdict']}" for r in res["results"]) or "无到期"))
    check_run(res, need_steps=int(expect) > 0)


def no_chrome_left(_res: dict) -> None:
    import subprocess
    out = subprocess.run(["pgrep", "-fl", "ce-chrome-"], capture_output=True, text=True).stdout.strip()
    if out:
        fail(f"巡检后还有残留浏览器进程：{out[:200]}")
    leftovers = list(Path("/tmp").glob("ce-chrome-*")) + list(Path(__import__("tempfile").gettempdir()).glob("ce-chrome-*"))
    if leftovers:
        fail(f"临时 profile 没删干净：{leftovers[:3]}")
    ok("无残留浏览器进程，临时 profile 已删除")


def l2_fixture(directory: Path) -> None:
    source = directory / "l2-source.mp4"
    # Exercise ~ expansion as well as paths relative to the timeline.
    home_source = "~/" + str(source.relative_to(Path.home()))
    data = {
        "project": {"width": 1080, "height": 1920, "fps": 30, "duration": 12},
        "vars": {"fob": "USD 8,500–9,800"},
        "shots": [
            {"id": "intro", "src": source.name, "in": 0, "out": 4, "protected": False},
            {"id": "engine", "src": home_source, "in": 4, "out": 7, "protected": True},
            {"id": "offer", "src": source.name, "in": 7, "out": 12, "protected": False},
        ],
        "locales": {"en": {"vo": [
            {"id": "intro", "shot": "intro", "text": "Welcome to our truck yard."},
            {"id": "price", "shot": "offer", "start": 0.1, "speed": 1.45,
             "text": "Guide price, {fob}.", "caption": "FOB guide price · {fob}"},
        ]}},
        "layers": [{"id": "fob", "template": "fob", "data": {"quote": "FOB · {fob}"},
                    "placements": [{"shot": "offer", "start": 0, "end": 5}]}],
        "original": {"sidechain": True},
        "bgm": {"type": "synth", "gain_db": -25},
    }
    (directory / "l2-original.json").write_text(json.dumps(data), encoding="utf-8")
    data["vars"]["fob"] = "USD 8,700–9,600"
    (directory / "l2-price.json").write_text(json.dumps(data), encoding="utf-8")


def l2(directory: Path) -> None:
    import hashlib
    import re
    import subprocess

    import yaml

    settings = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "config/engine.yaml").read_text(encoding="utf-8"))
    loudness = settings["loudness"]

    def checksum(path: Path) -> str:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def read_l2(case: str) -> tuple[dict, dict]:
        log = (directory / f"l2-{case}.log").read_text(encoding="utf-8")
        path = Path(next(line.removeprefix("运行记录 ") for line in log.splitlines() if line.startswith("运行记录 ")))
        run = json.loads(path.read_text(encoding="utf-8"))
        check_run({"run_dir": str(path.parent)})
        steps = {step["name"]: step for step in run["steps"]}
        log_path = path.parents[2] / "runlog.jsonl"
        if not any(row["run_id"] == run["run_id"] and row["status"] == "ok"
                   for row in map(json.loads, log_path.read_text(encoding="utf-8").splitlines())):
            fail(f"{case} 缺少 runlog.jsonl 记录")
        product = manifest(steps["package"]["product"])
        file = Path(steps["package"]["output"])
        if (Path(steps["package"]["product"]) / product["variants"][0]["path"] != file
                or checksum(file) != steps["assemble"]["output_sha256"]):
            fail(f"{case} 成品包或成片校验和不一致")
        media = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams",
            "-show_format", "-of", "json", str(file),
        ]))
        stream = media["streams"][0]
        if (stream["width"], stream["height"], stream["avg_frame_rate"]) != (1080, 1920, "30/1"):
            fail(f"{case} 成片规格错误")
        if abs(int(stream["nb_frames"]) - 360) > 1 or abs(float(media["format"]["duration"]) - 12) > 1 / 30:
            fail(f"{case} 成片时长误差超过 1 帧")
        proc = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(file), "-vn",
                               "-af", "ebur128=peak=true", "-f", "null", "-"],
                              capture_output=True, text=True, check=True)
        summary = proc.stderr.rsplit("Summary:", 1)[-1]
        lufs = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary)[1])
        peak = float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary)[1])
        if abs(lufs - loudness["I"]) > loudness["tolerance"] or peak > loudness["TP"] + 0.1:
            fail(f"{case} 响度或真峰超出容差：{lufs} LUFS / {peak} dBTP")
        stems = {}
        for stem in ("vo", "bgm", "original"):
            sound = subprocess.check_output([
                "ffmpeg", "-v", "error", "-i", str(path.parent / f"{stem}.wav"),
                "-af", "atrim=start_sample=192000:end_sample=336000",
                "-c:a", "pcm_s24le", "-f", "s24le", "-",
            ])
            if len(sound) != 144000 * 2 * 3 or any(sound) != (stem == "original"):
                fail(f"{case} 原声保护区 {stem} 采样异常")
            stems[stem] = {"sample_frames": len(sound) // 6, "zero": not any(sound)}
        rec = steps["artifacts"]
        table = {(item["kind"], item["id"]): item for item in rec["components"]}
        if not table or any(checksum(Path(item["path"])) != item["sha256"] for item in table.values()):
            fail(f"{case} 制品缺失或 SHA-256 不符")
        ok(f"{case} 1080×1920、30 fps、{stream['nb_frames']} 帧、{lufs} LUFS / {peak} dBTP；保护区配音和 BGM 全零")
        return rec, {"run": str(path), "output": str(file), "lufs": lufs, "peak": peak,
                     "frames": int(stream["nb_frames"]), "stems": stems, "sha256": checksum(file)}

    original, original_media = read_l2("original")
    price, price_media = read_l2("price")
    hot, hot_media = read_l2("hot")
    rebuild = {("layer", "fob"), ("wav", "price"), ("subtitle", "price"), ("composition", "offer")}

    def hashes(rec: dict) -> dict:
        return {(item["kind"], item["id"]): item["sha256"] for item in rec["components"]}

    got = {(item["kind"], item["id"]) for item in price["components"] if item["status"] == "rebuilt"}
    before, after = hashes(original), hashes(price)
    changed = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    if got != rebuild or changed != rebuild or price["tts_calls"] != 1:
        fail(f"改价重做 {sorted(got)}，哈希变化 {sorted(changed)}，TTS {price['tts_calls']} 次")
    if (any(hot["rebuilt"].values()) or hot["tts_calls"] or after != hashes(hot)
            or price_media["sha256"] != hot_media["sha256"]):
        fail("原样热跑产生了重做，或文件内容变化")
    (directory / "l2-acceptance.json").write_text(json.dumps({
        "original": original_media, "price": price_media, "hot": hot_media,
        "price_rebuilt": sorted(got), "price_tts": price["tts_calls"], "hot_tts": hot["tts_calls"],
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ok("改价只重做报价、价格 WAV、对应字幕和该镜合成，TTS 1 次；原样热跑全部命中")


if __name__ == "__main__":
    name, path, *rest = sys.argv[1:]
    if name in {"l2_fixture", "l2"}:
        globals()[name](Path(path))
    else:
        globals()[name](load(path), *rest)
