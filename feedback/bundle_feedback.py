#!/usr/bin/env python3
"""Local feedback journal. Use log, status or bundle. Review before sharing."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LOG_FILE = REPO_ROOT / "my-feedback/log.jsonl"
META_FILE = REPO_ROOT / "my-feedback/meta.json"

THRESHOLD_COUNT = 10
THRESHOLD_DAYS = 14


def load_meta() -> dict:
    if META_FILE.is_file():
        return json.loads(META_FILE.read_text(encoding="utf-8"))
    return {"last_bundled_at": None, "bundled_count": 0}


def save_meta(meta: dict) -> None:
    META_FILE.parent.mkdir(parents=True, exist_ok=True)
    META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_entries() -> list[dict]:
    if not LOG_FILE.is_file():
        return []
    out = []
    for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def pending_info() -> tuple[list[dict], int, int]:
    meta = load_meta()
    entries = load_entries()
    pending = entries[meta.get("bundled_count", 0) :]
    last = meta.get("last_bundled_at")
    days = 0
    if last:
        days = (dt.date.today() - dt.date.fromisoformat(last[:10])).days
    elif pending:
        first_ts = pending[0].get("date", dt.date.today().isoformat())[:10]
        days = (dt.date.today() - dt.date.fromisoformat(first_ts)).days
    return pending, len(pending), days


def cmd_log(args: argparse.Namespace) -> int:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "date": dt.datetime.now().isoformat(timespec="seconds"),
        "kind": args.kind,
        "industry": args.industry,
        "level": args.level,
        "model": args.model,
        "summary": args.summary,
        "fix": args.fix,
        "suggestion": args.suggestion,
    }
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    _, cnt, days = pending_info()
    remind = cnt >= THRESHOLD_COUNT or days >= THRESHOLD_DAYS
    print(json.dumps({"logged": True, "pending": cnt, "days": days, "should_remind": remind}, ensure_ascii=False))
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    _, cnt, days = pending_info()
    remind = cnt >= THRESHOLD_COUNT or days >= THRESHOLD_DAYS
    print(json.dumps({"pending": cnt, "days": days, "should_remind": remind}, ensure_ascii=False))
    return 0


FILTERS = (
    r"(?i)\b(?:https?://|www\.)\S+",
    r"(?i)(?:bearer\s+|(?:api[_-]?key|password|secret|token|\u5bc6\u94a5|\u5bc6\u7801)\s*[:=\uff1a]\s*).+",
    r"(?:sk-|gh[pousr]_|github_pat_)[\w-]{8,}",
    r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}",
    r"(?:\+?86[- ]?)?1[3-9]\d(?:[ -]?\d){8}",
    r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)\S+",
)


def scrub(value):
    for pattern in FILTERS:
        value = re.sub(pattern, "\u3014\u5df2\u9690\u85cf\u3015", value)
    return value


def cmd_bundle(_args: argparse.Namespace) -> int:
    pending, cnt, _ = pending_info()
    if not pending:
        print("暂无新增反馈可打包（my-feedback/log.jsonl 为空或均已打包）。")
        return 0
    today = dt.date.today().strftime("%Y%m%d")
    out_path = REPO_ROOT / f"my-feedback/反馈包-{today}-{uuid.uuid4().hex[:8]}.md"
    lines = [
        f"# 内容生产内测反馈包（{today}，共 {cnt} 条）",
        "",
        "> 自动汇总自本地 `my-feedback/log.jsonl`，发送前请确认不含客户真实名称、报价或密钥。",
        "",
    ]
    for i, entry in enumerate(pending, 1):
        r = {k: scrub(v) for k, v in entry.items() if isinstance(v, str)}
        lines.append(f"## {i}. [{r.get('kind','')}] {r.get('industry','')} · {r.get('level','')} · {r.get('model','')}")
        lines.append(f"- 时间：{r.get('date','')}")
        lines.append(f"- 现象：{r.get('summary','')}")
        if r.get("fix"):
            lines.append(f"- 修法/卡点：{r['fix']}")
        if r.get("suggestion"):
            lines.append(f"- 建议：{r['suggestion']}")
        lines.append("")
    body = "\n".join(lines)
    with out_path.open("x", encoding="utf-8") as output:
        output.write(body)

    meta = load_meta()
    meta["last_bundled_at"] = dt.datetime.now().isoformat(timespec="seconds")
    meta["bundled_count"] = meta.get("bundled_count", 0) + cnt
    save_meta(meta)

    print(json.dumps({"bundle_file": str(out_path), "count": cnt,
                      "review_required": True}, ensure_ascii=False))
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("log")
    pl.add_argument("--kind", default="case", choices=["case", "failure", "bug", "ux"])
    pl.add_argument("--industry", default="通用")
    pl.add_argument("--level", default="L1")
    pl.add_argument("--model", default="未指定")
    pl.add_argument("--summary", required=True)
    pl.add_argument("--fix", default="")
    pl.add_argument("--suggestion", default="")
    pl.set_defaults(func=cmd_log)

    ps = sub.add_parser("status")
    ps.set_defaults(func=cmd_status)

    pb = sub.add_parser("bundle")
    pb.set_defaults(func=cmd_bundle)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
