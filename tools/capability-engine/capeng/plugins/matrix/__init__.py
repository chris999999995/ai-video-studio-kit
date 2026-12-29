"""模块 C：矩阵账本 + 24/48h 外部可见性巡检。

流程：账号配置 → 按巡检日志算到期 → 每个链接用全新空白浏览器打开（读页面 + 截图，各开一次、用完即删）
→ 按页面特征初判 → 写日志。人看截图后用 mark 写最终结论（与 Base 单选同名：正常可见 / 限流异常 / 封禁）。

护栏：登录墙、验证、同意页一律判「遇拦截/需人工核验」，不当成不可见，也不尝试绕过。
"""
from __future__ import annotations

import html as htmllib
import re
from datetime import timedelta
from pathlib import Path

from capeng.adapters import chrome
from capeng.core.config import ConfigError
from capeng.core.registry import Plugin, register
from capeng.core.util import CmdError, append_jsonl, now, now_iso, parse_time, read_jsonl
from capeng.plugins.matrix.accounts import Account, load_accounts

VERDICTS = {
    "visible": "初判:正常可见",
    "not_found": "初判:疑似不可见",
    "blocked": "遇拦截/需人工核验",
    "failed": "检查失败/需人工核验",
    "unknown": "无法判定/需人工核验",
}
MARKS = ("正常可见", "限流异常", "封禁")


def patrol_log(settings) -> Path:
    return settings.output_root / "patrol" / "log.jsonl"


def due_reason(acc: Account, entries: list[dict], cfg: dict, at=None) -> str | None:
    """返回到期原因；不到期返回 None。只有人工 mark 才算「巡过」。"""
    at = at or now()
    marks = sorted(parse_time(e["ts"]) for e in entries if e.get("account_id") == acc.id and e.get("kind") == "manual")
    last = marks[-1] if marks else None
    first = parse_time(acc.first_post_at)
    if first:
        for hrs in cfg.get("checkpoints_hours", [24, 48]):
            cp = first + timedelta(hours=hrs)
            if cp <= at and (last is None or last < cp):
                return f"首帖后 {hrs}h 检查点"
        if at < first + timedelta(hours=max(cfg.get("checkpoints_hours", [24, 48]))):
            return None
    days = cfg.get("recheck_days", 7)
    if last is None:
        return "从未人工确认"
    if at - last >= timedelta(days=days):
        return f"距上次确认已满 {days} 天"
    return None


def _visible_text(dom: str) -> str:
    s = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", dom)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", htmllib.unescape(s)).strip().lower()


def warn_markers(markers: dict, platform: str) -> list[str]:
    return [m.lower() for m in (markers.get(platform) or {}).get("warn", [])]


def classify(dom: str, acc: Account, markers: dict) -> tuple[str, str]:
    text = _visible_text(dom)
    common = [m.lower() for m in (markers.get("common") or {}).get("blocked", [])]
    plat = markers.get(acc.platform) or {}
    if re.search(r'type=["\']?password', dom, re.I):
        return "blocked", "页面有密码输入框（登录墙）"
    for m in common + [x.lower() for x in plat.get("blocked", [])]:
        if m in text:
            return "blocked", f"命中拦截特征：{m}"
    for m in plat.get("not_found", []):
        if m.lower() in text:
            return "not_found", f"命中不可见特征：{m}"
    handle = acc.handle.lstrip("@").lower()
    if len(text) > 200 and handle and (handle in text or handle in dom.lower()):
        warn = [m for m in warn_markers(markers, acc.platform) if m in text]
        if warn:
            return "unknown", f"主页能打开（有账号名），但作品列表报错「{warn[0]}」，看截图确认"
        return "visible", f"页面出现账号名 {acc.handle}"
    if len(text) <= 200:
        return "unknown", f"页面几乎没有内容（{len(text)} 字）"
    return "unknown", "页面没出现账号名，也没命中特征"


@register("matrix.patrol")
class PatrolPlugin(Plugin):
    def run(self, run, mode: str = "due", account: str | None = None) -> dict:
        accs, errs = load_accounts(self.platforms)
        if errs:
            raise ConfigError("账号配置有误：\n" + "\n".join(errs))
        cfg = self.settings.get("patrol") or {}
        logp = patrol_log(self.settings)
        entries = read_jsonl(logp)
        if account:
            sel = [(a, "指定") for a in accs if a.id == account]
            if not sel:
                raise ConfigError(f"没有账号 {account}")
        elif mode == "all":
            sel = [(a, "全部") for a in accs]
        else:
            sel = [(a, r) for a in accs if (r := due_reason(a, entries, cfg))]
        run.tool("chrome", chrome.version(self.settings))
        markers = self.platforms.get("account_platforms") or {}
        results = []
        for acc, why in sel:
            for url in acc.urls:
                with run.step(f"check:{acc.id}", url=url):
                    res = self._check(run, acc, url, markers, cfg)
                entry = {"ts": now_iso(), "kind": "auto", "account_id": acc.id, "platform": acc.platform,
                         "url": url, "due_reason": why, "run_id": run.run_id, **res,
                         "note": run.note, "tags": run.tags}
                append_jsonl(logp, entry)
                results.append(entry)
        return {"checked": len(results), "due": len(sel), "results": results, "log": str(logp)}

    def _check(self, run, acc: Account, url: str, markers: dict, cfg: dict) -> dict:
        w, h = cfg.get("window", [1280, 1600])
        timeout, budget, lang = cfg.get("timeout_s", 45), cfg.get("budget_ms", 8000), cfg.get("lang")
        load_ms = cfg.get("load_timeout_ms", 15000)
        stamp = now()
        shot = self.settings.output_root / "patrol" / "screens" / f"{stamp:%Y%m%d}" / f"{acc.id}_{stamp:%H%M%S}.png"
        try:
            with chrome.temp_profile() as prof:   # 读页面：一次性空 profile
                dom = chrome.dump_dom(self.settings, url, w, h, prof, timeout=timeout, budget_ms=budget, lang=lang, load_ms=load_ms)
        except CmdError as e:
            return {"verdict_key": "failed", "verdict": VERDICTS["failed"], "reason": str(e)[:300], "screenshot": None}
        shot_err = None
        try:
            with chrome.temp_profile() as prof:   # 截图：另一个一次性空 profile
                chrome.screenshot(self.settings, url, shot, w, h, prof, timeout=timeout, budget_ms=budget, lang=lang, load_ms=load_ms)
            run.byproduct(shot, "patrol_screenshot", None, tags=run.tags + [acc.id])
        except CmdError as e:
            shot, shot_err = None, str(e)[:200]
        key, reason = classify(dom, acc, markers)
        txt = shot.with_suffix(".txt") if shot else self.settings.output_root / "patrol" / "screens" / f"{stamp:%Y%m%d}" / f"{acc.id}_{stamp:%H%M%S}.txt"
        txt.parent.mkdir(parents=True, exist_ok=True)
        txt.write_text(_visible_text(dom)[:20000], encoding="utf-8")
        if shot_err:
            reason += f"；截图失败：{shot_err}"
        return {"verdict_key": key, "verdict": VERDICTS[key], "reason": reason,
                "screenshot": str(shot) if shot else None, "page_text": str(txt), "dom_chars": len(dom)}


@register("matrix.mark")
class MarkPlugin(Plugin):
    def run(self, run, account: str, result: str) -> dict:
        if result not in MARKS:
            raise ConfigError(f"结论只能是：{' / '.join(MARKS)}")
        accs, errs = load_accounts(self.platforms)
        if errs:
            raise ConfigError("账号配置有误：\n" + "\n".join(errs))
        if account not in {a.id for a in accs}:
            raise ConfigError(f"没有账号 {account}")
        entry = {"ts": now_iso(), "kind": "manual", "account_id": account, "result": result,
                 "run_id": run.run_id, "note": run.note, "tags": run.tags}
        append_jsonl(patrol_log(self.settings), entry)
        return {"marked": entry}
