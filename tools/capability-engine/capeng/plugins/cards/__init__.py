"""模块 A：数据图文产线。数据文件 → 版式模板 → Chrome 渲染 → 校验 → 按平台出成品包。"""
from __future__ import annotations

import re
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup, escape
from PIL import Image

from capeng.adapters import chrome
from capeng.core.config import TEMPLATE_DIR, ConfigError, load_yaml, resolve_input
from capeng.core.job import Job, make_job_id
from capeng.core.package import write_product
from capeng.core.registry import Plugin, register
from capeng.core.util import now


def rich(text) -> Markup:
    """行内写法：*重点* → <em>，换行 → <br>。其余全部转义。"""
    s = str(escape("" if text is None else str(text)))
    s = re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
    return Markup(s.replace("\n", "<br>"))


def check_png(path: Path, w: int, h: int) -> dict:
    size = path.stat().st_size
    if size <= 20 * 1024:
        raise ValueError(f"{path.name}: 文件仅 {size:,} bytes，须大于 20 KB")
    with Image.open(path) as im:
        if im.format != "PNG" or im.size != (w, h):
            raise ValueError(f"{path.name}: 格式或尺寸不对 ({im.format}, {im.size})")
        im.verify()
    with Image.open(path) as im:
        gray = im.convert("L")
        lo, hi = gray.getextrema()
        hist = gray.histogram()
        if hi - lo < 40 or max(hist) / (w * h) >= 0.995:
            raise ValueError(f"{path.name}: 画面空白或近乎单色")
    return {"bytes": size, "size": [w, h], "ok": True}


@register("cards.build")
class CardsPlugin(Plugin):
    def run(self, run, data: str) -> dict:
        cfg = self.line.get("cards")
        if not cfg:
            raise ConfigError(f"业务线 {self.line['key']} 没有 cards 配置")
        data_path = resolve_input(data)
        if not data_path.exists():
            raise ConfigError(f"数据文件不存在：{data_path}")
        doc = load_yaml(data_path)
        sets = doc.get("sets") or []
        if not sets:
            raise ConfigError("数据文件里没有 sets")

        targets: list[str] = cfg["targets"]
        groups: "OrderedDict[tuple[int, int], list[str]]" = OrderedDict()
        for p in targets:
            spec = self.platforms["platforms"].get(p)
            if not spec or spec.get("kind") != "image":
                raise ConfigError(f"平台 {p} 不是图片规格，检查 config/platforms.yaml")
            groups.setdefault(tuple(spec["size"]), []).append(p)
        page_filter: dict = cfg.get("platform_pages") or {}

        env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=True,
                          trim_blocks=False, lstrip_blocks=False)
        env.filters["rich"] = rich
        tpl = env.get_template(cfg["template"])
        run.tool("chrome", chrome.version(self.settings))

        date_str = str(doc.get("date") or f"{now():%Y%m%d}")
        products_dir = self.settings.output_root / "products"
        params = {k: doc.get(k, "待填") for k in ("rights", "ai_generated", "disclosure")}
        jobs, tasks = [], []
        with run.step("template", sets=len(sets)):
            for s in sets:
                job = Job(
                    job_id=make_job_id(products_dir, self.line["code"], date_str, hint=str(s.get("id")) if s.get("id") else None),
                    line=self.line["key"], pipeline=self.pipeline,
                    inputs={"data": str(data_path), "set_id": s.get("id"), "name": s.get("name")},
                    targets=targets, params=params, note=run.note, tags=run.tags,
                )
                jobs.append(job)
                pages = s.get("pages") or []
                for idx, page in enumerate(pages, 1):
                    for (w, h), plats in groups.items():
                        use = [p for p in plats if not page_filter.get(p) or idx in page_filter[p]]
                        if not use:
                            continue
                        html = tpl.render(t=self.line["theme"], w=w, h=h, set=s, page=page,
                                          idx=idx, total=len(pages), lang_attr="zh-CN" if self.line.get("lang") == "zh" else "en")
                        stem = f"{idx:02d}-{page.get('key', idx)}_{w}x{h}"
                        hp = run.dir / job.job_id / f"{stem}.html"
                        hp.parent.mkdir(parents=True, exist_ok=True)
                        hp.write_text(html, encoding="utf-8")
                        run.byproduct(hp, "card_html", job.job_id)
                        tasks.append({"job": job, "idx": idx, "key": page.get("key", str(idx)),
                                      "w": w, "h": h, "platforms": use, "html": hp,
                                      "png": hp.with_suffix(".png"), "name": f"{stem}.png"})

        workers = int(self.settings.get("render_workers", 4))

        def render(t):
            t0 = perf_counter()
            with chrome.temp_profile() as prof:
                chrome.screenshot(self.settings, t["html"].as_uri(), t["png"], t["w"], t["h"], prof, timeout=90)
            t["seconds"] = round(perf_counter() - t0, 3)
            return t

        with run.step("render", cards=len(tasks), workers=workers):
            with ThreadPoolExecutor(max_workers=workers) as ex:
                list(ex.map(render, tasks))
        for t in tasks:
            run.steps.append({"name": f"render:{t['job'].job_id}:{t['name']}", "status": "ok", "seconds": t["seconds"]})

        checks: dict[str, dict] = {}
        with run.step("validate"):
            for t in tasks:
                checks.setdefault(t["job"].job_id, {})[t["name"]] = check_png(t["png"], t["w"], t["h"])

        products = []
        with run.step("package"):
            for job in jobs:
                variants = [{"file": t["png"], "name": t["name"], "platforms": t["platforms"],
                             "spec": {"w": t["w"], "h": t["h"]}, "meta": {"page": t["idx"], "key": t["key"]}}
                            for t in tasks if t["job"] is job]
                pdir = write_product(self.settings, run, job, variants, checks=checks.get(job.job_id))
                products.append({"job_id": job.job_id, "dir": str(pdir), "files": len(variants)})
        return {"products": products, "cards": len(tasks)}
