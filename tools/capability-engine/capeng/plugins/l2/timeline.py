"""Read fixed-length shot slots and validate all timeline references."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from capeng.core.util import CmdError

LOCALES = {"en": "a", "fr": "f", "es": "e"}
VARIABLE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
USD = re.compile(r"USD ([1-9]\d{0,2}(?:,\d{3})*|0)(?:[–-]([1-9]\d{0,2}(?:,\d{3})*|0))?")


def spoken_fob(value: str, locale: str) -> str:
    from num2words import num2words

    match = USD.fullmatch(value)
    if not match:
        raise CmdError("vars.fob 须为 USD 金额或金额区间，使用千位逗号")
    separator, currency = {
        "en": (" to ", " U.S. dollars"),
        "fr": (" à ", " dollars américains"),
        "es": (" a ", " dólares estadounidenses"),
    }[locale]
    amounts = [num2words(int(amount.replace(",", "")), lang=locale)
               for amount in match.groups() if amount is not None]
    return separator.join(amounts) + currency


def substitute(template: str, variables: dict, locale: str | None = None) -> str:
    if not isinstance(template, str):
        raise CmdError("口播、字幕及图层变量须为文本")

    def replace(match: re.Match) -> str:
        name = match[1]
        if name not in variables:
            raise CmdError(f"未定义时间轴变量 {name}")
        value = variables[name]
        return spoken_fob(value, locale) if locale and name == "fob" else value

    return VARIABLE.sub(replace, template)


def number(value, field: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise CmdError(f"{field} 必须是有限数字")
    return float(value)


def named_rows(data: dict, name: str) -> dict[str, dict]:
    rows = data[name]
    if not isinstance(rows, list):
        raise CmdError(f"{name} 必须是数组")
    result = {}
    for row in rows:
        ident = row["id"]
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", ident) or ident in result:
            raise CmdError(f"{name} 的 id 无效或重复：{ident}")
        result[ident] = dict(row)
    return result


def read(path: Path, media_dir: Path, voices: dict, locale: str | None = None) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    project = data["project"]
    width, height, fps = (project[k] for k in ("width", "height", "fps"))
    if any(type(x) is not int or x <= 0 for x in (width, height, fps)) or width % 2 or height % 2:
        raise CmdError("项目规格需要正整数尺寸与帧率，宽高需要为偶数")
    shots = named_rows(data, "shots")
    if not shots:
        raise CmdError("时间轴需要至少一个镜头")
    position = 0
    for ident, shot in shots.items():
        source = (media_dir / Path(shot["src"]).expanduser()).resolve()
        if not source.is_file():
            raise CmdError(f"{ident} 找不到素材：{source}")
        start, end = (number(shot[k], f"{ident}.{k}") for k in ("in", "out"))
        frames = (end - start) * fps
        if start < 0 or frames < 1 or abs(frames - round(frames)) > 1e-6:
            raise CmdError(f"{ident} 需使用非负入点和整帧长度的镜头槽")
        if type(shot["protected"]) is not bool:
            raise CmdError(f"{ident}.protected 必须是布尔值")
        shot["fit"] = shot.get("fit", "crop")
        if shot["fit"] not in ("crop", "blur-fit"):
            raise CmdError(f"{ident}.fit 须为 crop 或 blur-fit")
        shot.update(source=source, frames=round(frames), start_frame=position,
                    duration=round(frames) / fps)
        position += shot["frames"]
    if "duration" in project and abs(number(project["duration"], "project.duration") * fps - position) > 1e-6:
        raise CmdError("project.duration 与镜头总帧数不符")
    variables = data.get("vars", {})
    if not isinstance(variables, dict) or any(not isinstance(v, str) for v in variables.values()):
        raise CmdError("vars 须为字符串映射")
    if "locales" in data:
        locale = locale or "en"
        if locale not in LOCALES or locale not in data["locales"]:
            raise CmdError(f"时间轴未定义语言 {locale}")
        vo = named_rows(data["locales"][locale], "vo")
    else:
        if locale is not None:
            raise CmdError("该时间轴没有 locales")
        vo = named_rows(data, "vo")
    custom_captions = []
    for ident, line in vo.items():
        if locale:
            line.setdefault("lang", voices[locale]["lang"])
            line.setdefault("voice", voices[locale]["voice"])
        shot = shots[line["shot"]]
        line["start"] = number(line.get("start", 0), f"{ident}.start")
        if shot["protected"] or not 0 <= line["start"] < shot["duration"]:
            raise CmdError(f"{ident} 的配音起点无效或位于保护区")
        if (line["lang"] not in {"a", "b", "z", "f", "e"}
                or not re.fullmatch(r"[a-z]+_[a-z]+", line["voice"])
                or (locale and (line["lang"] != LOCALES[locale]
                                or not line["voice"].startswith(LOCALES[locale])))):
            raise CmdError(f"{ident} 的语言或音色无效")
        line["speed"] = number(line.get("speed", 1), f"{ident}.speed")
        if not 0.5 <= line["speed"] <= 2:
            raise CmdError(f"{ident}.speed 须介于 0.5 与 2")
        if "caption" in line and line["caption"] != line["text"]:
            custom_captions.append(ident)
        line["caption"] = substitute(line.get("caption", line["text"]), variables)
        line["text"] = substitute(line["text"], variables, locale)
        if any(not line[key].strip() or any(c in line[key] for c in "\r\n")
               for key in ("text", "caption")):
            raise CmdError(f"{ident} 需要单行配音及字幕文字")
    layers = named_rows(data, "layers")
    for ident, layer in layers.items():
        field = {"fob": "quote", "cta": "label"}.get(layer["template"])
        if not field:
            raise CmdError(f"{ident} 的图层模板无效")
        layer["data"] = {field: substitute(layer["data"][field], variables)}
        if not layer["placements"]:
            raise CmdError(f"{ident} 需要至少一个图层位置")
        for placement in layer["placements"]:
            shot = shots[placement["shot"]]
            start, end = (number(placement[k], f"{ident}.{k}") for k in ("start", "end"))
            if not 0 <= start < end <= shot["duration"]:
                raise CmdError(f"{ident} 的图层起止时间超出镜头槽")
    bgm = data["bgm"]
    if bgm["type"] != "synth" or not -60 <= number(bgm["gain_db"], "bgm.gain_db") <= 0:
        raise CmdError("bgm 需要 synth 类型及 -60 到 0 dB 的增益")
    original = data.get("original", {})
    duck = original.get("sidechain", False)
    if type(duck) is not bool:
        raise CmdError("original.sidechain 须为布尔值")
    return {"spec": (width, height, fps), "shots": shots, "vo": vo,
            "layers": layers, "bgm": bgm, "duck_original": duck, "locale": locale,
            "frames": position, "custom_captions": custom_captions}
