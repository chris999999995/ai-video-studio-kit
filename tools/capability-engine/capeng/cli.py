"""命令行入口：ce <模块> <动作>。加 --json 输出机器可读结果（smoke 测试用）。"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from capeng import __version__
from capeng.core import registry
from capeng.core.config import ConfigError, list_lines, load_platforms, load_settings
from capeng.core.runner import execute
from capeng.core.util import CmdError, read_jsonl
from capeng.plugins import l2


def _out(args, data: dict, human: list[str]) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, ensure_ascii=False, default=str))
    else:
        print("\n".join(human))


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--note", help="备注（写进 run.json 和副产品索引）")
    p.add_argument("--tag", action="append", default=[], help="标签，可重复；以后按标签导出素材")
    p.add_argument("--json", action="store_true", help="输出 JSON")


def _steps(res: dict) -> list[str]:
    return [f"  · {s['name']:<40} {s['seconds']:>7.2f}s  {s['status']}" for s in res.get("steps", [])
            if ":" not in s["name"] or s["name"].startswith(("render:1", "verify", "check"))]


def cmd_doctor(args) -> int:
    from capeng.adapters import chrome, ffmpeg as ffm
    st = load_settings()
    rows, ok = {}, True
    checks = [("ffmpeg(带字幕滤镜)", lambda: ffm.version(st)), ("chrome", lambda: chrome.version(st))]
    for name, fn in checks + l2.doctor_checks(st):
        try:
            rows[name] = fn()
        except Exception as e:  # noqa: BLE001
            rows[name], ok = f"缺失：{e}", False
    try:
        import mlx_whisper  # noqa: F401
        rows["mlx_whisper"] = "已安装"
    except Exception as e:  # noqa: BLE001
        rows["mlx_whisper"], ok = f"缺失：{e}", False
    rows["output_root"] = str(st.output_root)
    rows["lines"] = ", ".join(list_lines())
    rows["pipelines"] = ", ".join(registry.names())
    _out(args, {"ok": ok, "version": __version__, **rows},
         [f"能力引擎 {__version__}"] + [f"  {k}: {v}" for k, v in rows.items()] + ["全部就绪" if ok else "有缺失"])
    return 0 if ok else 1


def cmd_cards_build(args) -> int:
    res = execute("cards.build", args.line, {"data": args.data}, note=args.note, tags=args.tag)
    human = [f"图卡完成：{res['cards']} 张，{len(res['products'])} 个成品包，用时 {res['seconds']:.1f}s",
             *[f"  {p['job_id']}  {p['dir']}" for p in res["products"]], f"运行记录：{res['run_dir']}/run.json"]
    _out(args, res, human)
    return 0


def cmd_video_assemble(args) -> int:
    kw = {"input": args.input, "title": args.title, "job_id": args.job_id, "fit": args.fit,
          "targets": args.targets.split(",") if args.targets else None}
    res = execute("video.assemble", args.line, kw, note=args.note, tags=args.tag)
    human = [f"视频完成：{res['products'][0]['job_id']}，字幕 {res['cues']} 条，用时 {res['seconds']:.1f}s",
             f"  源响度 {res['loudness_source']} LUFS"]
    human += [f"  {k}: {v['duration']}s  {v['lufs']} LUFS  画幅={v['fit']}" for k, v in res["checks"].items()]
    human += [f"成品包：{res['products'][0]['dir']}", *_steps(res)]
    _out(args, res, human)
    return 0


def cmd_accounts(args) -> int:
    from capeng.plugins.matrix import due_reason, patrol_log
    from capeng.plugins.matrix.accounts import load_accounts
    st = load_settings()
    accs, errs = load_accounts(load_platforms())
    if args.action == "validate" or errs:
        _out(args, {"ok": not errs, "errors": errs, "count": len(accs)},
             ["账号配置有误：", *errs] if errs else [f"账号配置通过：{len(accs)} 个"])
        return 1 if errs else 0
    entries = read_jsonl(patrol_log(st))
    rows = []
    for a in accs:
        last = next((e for e in reversed(entries) if e.get("account_id") == a.id and e.get("kind") == "manual"), None)
        rows.append({**a.to_dict(), "due": due_reason(a, entries, st.get("patrol") or {}),
                     "last_mark": last and f"{last['result']} @ {last['ts']}"})
    _out(args, {"accounts": rows},
         [f"{r['id']:<14} {r['platform']:<10} {r['handle']:<16} 到期={r['due'] or '否'}  上次确认={r['last_mark'] or '无'}" for r in rows])
    return 0


def cmd_patrol_run(args) -> int:
    mode = "all" if args.all else "due"
    res = execute("matrix.patrol", None, {"mode": mode, "account": args.account}, note=args.note, tags=args.tag)
    human = [f"巡检完成：{res['due']} 个号，{res['checked']} 个链接，用时 {res['seconds']:.1f}s"]
    human += [f"  {r['account_id']:<14} {r['verdict']:<14} {r['reason']}\n      截图：{r['screenshot']}" for r in res["results"]]
    human.append(f"日志：{res['log']}；看完截图用：ce patrol mark <账号> 正常可见|限流异常|封禁")
    _out(args, res, human)
    return 0


def cmd_patrol_mark(args) -> int:
    res = execute("matrix.mark", None, {"account": args.account, "result": args.result}, note=args.note, tags=args.tag)
    _out(args, res, [f"已记录：{args.account} → {args.result}"])
    return 0


def cmd_runs(args) -> int:
    st = load_settings()
    if args.action == "show":
        p = st.output_root / "runs" / args.run_id / "run.json"
        print(p.read_text(encoding="utf-8"))
        return 0
    rows = read_jsonl(st.output_root / "runlog.jsonl")[-args.n:]
    _out(args, {"runs": rows}, [f"{r['run_id']:<46} {r['status']:<6} {r['seconds']:>7.1f}s  {','.join(r.get('products') or [])}" for r in rows])
    return 0


def cmd_byproducts(args) -> int:
    st = load_settings()
    rows = read_jsonl(st.output_root / "byproducts" / "index.jsonl")
    if args.tag:
        rows = [r for r in rows if args.tag in (r.get("tags") or [])]
    if args.kind:
        rows = [r for r in rows if r.get("kind") == args.kind]
    if args.action == "export":
        dest = Path(args.to).expanduser()
        dest.mkdir(parents=True, exist_ok=True)
        n = 0
        for r in rows:
            src = Path(r["path"])
            if src.exists():
                shutil.copy2(src, dest / f"{r['run_id']}__{src.name}")
                n += 1
        _out(args, {"exported": n, "to": str(dest)}, [f"已导出 {n} 个文件到 {dest}"])
        return 0
    rows = rows[-args.n:]
    _out(args, {"byproducts": rows}, [f"{r['kind']:<18} {r.get('job_id') or '-':<22} {Path(r['path']).name}  {r.get('tags')}" for r in rows])
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ce", description="能力引擎：内容生产 + 多账号管理")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("doctor", help="检查环境")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_doctor)

    cards = sub.add_parser("cards", help="模块 A：数据图文").add_subparsers(dest="action", required=True)
    p = cards.add_parser("build", help="数据文件 → 多平台图卡")
    p.add_argument("--line", required=True)
    p.add_argument("--data", required=True)
    _common(p)
    p.set_defaults(fn=cmd_cards_build)

    video = sub.add_parser("video", help="模块 B：视频装配").add_subparsers(dest="action", required=True)
    p = video.add_parser("assemble", help="素材 → 字幕 + 响度 + 多规格")
    p.add_argument("--line", required=True)
    p.add_argument("--input", required=True)
    p.add_argument("--title")
    p.add_argument("--job-id")
    p.add_argument("--fit", choices=["auto", "cover", "blur"])
    p.add_argument("--targets", help="覆盖业务线默认平台，逗号分隔")
    _common(p)
    p.set_defaults(fn=cmd_video_assemble)

    p = sub.add_parser("accounts", help="模块 C：账号配置")
    p.add_argument("action", choices=["list", "validate"])
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_accounts)

    patrol = sub.add_parser("patrol", help="模块 C：可见性巡检").add_subparsers(dest="action", required=True)
    p = patrol.add_parser("run", help="巡检到期账号（默认）或全部")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--due", action="store_true", help="只巡到期的（默认）")
    g.add_argument("--all", action="store_true")
    g.add_argument("--account")
    _common(p)
    p.set_defaults(fn=cmd_patrol_run)
    p = patrol.add_parser("mark", help="写人工结论")
    p.add_argument("account")
    p.add_argument("result", choices=["正常可见", "限流异常", "封禁"])
    _common(p)
    p.set_defaults(fn=cmd_patrol_mark)

    p = sub.add_parser("runs", help="运行日志")
    p.add_argument("action", choices=["ls", "show"], nargs="?", default="ls")
    p.add_argument("run_id", nargs="?")
    p.add_argument("-n", type=int, default=15)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_runs)

    p = sub.add_parser("byproducts", help="副产品索引")
    p.add_argument("action", choices=["ls", "export"], nargs="?", default="ls")
    p.add_argument("--tag")
    p.add_argument("--kind")
    p.add_argument("--to", default="~/Movies/内容工厂/导出")
    p.add_argument("-n", type=int, default=30)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_byproducts)
    l2.register_cli(sub)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (ConfigError, CmdError, FileNotFoundError, KeyError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
