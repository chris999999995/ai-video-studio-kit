#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Record, inspect or merge local review notes under my-feedback/."""
import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

LOCAL_DIR = Path(__file__).resolve().parents[3] / "my-feedback"
LOG_FILE = LOCAL_DIR / "review.jsonl"
DICT_FILE = LOCAL_DIR / "fixes.md"


def make_id(record: dict) -> str:
    raw = f"{record.get('date','')}|{record.get('category','')}|{record.get('issue','')}|{record.get('fix','')}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def cmd_record(args):
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    rec = {
        "date": now_str,
        "tester": args.tester or "self",
        "model": args.model or "Wan3.0",
        "category": args.category,
        "duration_s": args.duration,
        "speech_rate": args.rate,
        "status": args.status,  # pass_first_try | fixed_and_passed | unresolved
        "shot": args.shot or "",
        "issue": (args.issue or "").strip(),
        "root_cause": (args.cause or "").strip(),
        "fix": (args.fix or "").strip(),
        "notes": (args.notes or "").strip(),
    }
    rec["id"] = make_id(rec)

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing_ids = set()
    if LOG_FILE.exists():
        for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                existing_ids.add(json.loads(line).get("id"))
            except Exception:
                pass

    if rec["id"] not in existing_ids:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"✅ 已写入实测迭代日志: {LOG_FILE} (ID: {rec['id']})")
    else:
        print(f"ℹ️  该条记录已存在于日志中 (ID: {rec['id']})，跳过重复写入。")

    # 如果勾选了 --sync-dict 且有明确的 issue + fix，自动同步进 06 翻车修法字典表
    if args.sync_dict and rec["issue"] and rec["fix"]:
        if not DICT_FILE.exists():
            DICT_FILE.write_text("| 序号 | 现象 | 原因 | 修法 | 来源 |\n|---|---|---|---|---|\n", encoding="utf-8")
        content = DICT_FILE.read_text(encoding="utf-8")
        if rec["issue"] in content and rec["fix"] in content:
            print("ℹ️  翻车修法字典中已存在相同条目，无需重复追加。")
        else:
            marker = "<!-- AUTO_ITERATION_APPEND_ANCHOR -->"
            # 计算当前最大编号
            import re
            nums = [int(n) for n in re.findall(r"^\|\s*(\d+)\s*\|", content, re.MULTILINE)]
            next_num = (max(nums) + 1) if nums else 1
            cause_str = rec["root_cause"] or "实测触发模型生成边界"
            source_str = f"{rec['category']}·{rec['duration_s']}s ({rec['date'][:10]} 实测验证)"
            new_row = f"| {next_num} | **{rec['issue']}** | {cause_str} | {rec['fix']} | {source_str} |"

            if marker in content:
                updated = content.replace(marker, f"{new_row}\n{marker}")
            else:
                updated = content.rstrip() + f"\n{new_row}\n"
            DICT_FILE.write_text(updated, encoding="utf-8")
            print(f"✅ 已自动将该修法沉淀至本地 fixes.md第 #{next_num} 条！")


def cmd_merge(args):
    source = args.source.strip()
    records_to_add = []

    if source.startswith("VPC_FEEDBACK::"):
        payload = source.split("VPC_FEEDBACK::", 1)[1].strip()
        records_to_add.append(json.loads(payload))
    else:
        src_path = Path(source)
        if not src_path.exists():
            print(f"❌ 找不到要合并的文件或有效回传码: {source}", file=sys.stderr)
            sys.exit(1)
        for line in src_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("VPC_FEEDBACK::"):
                line = line.split("VPC_FEEDBACK::", 1)[1].strip()
            records_to_add.append(json.loads(line))

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing_ids = set()
    if LOG_FILE.exists():
        for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    existing_ids.add(json.loads(line).get("id"))
                except Exception:
                    pass

    added = 0
    with LOG_FILE.open("a", encoding="utf-8") as f:
        for rec in records_to_add:
            rid = rec.get("id") or make_id(rec)
            rec["id"] = rid
            if rid not in existing_ids:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                existing_ids.add(rid)
                added += 1

    print(f"✅ 合并完成：新增 {added} 条实测记录，跳过 {len(records_to_add) - added} 条重复记录。")


def cmd_stats(_args):
    if not LOG_FILE.exists():
        print("暂无实测回传记录。")
        return
    records = []
    for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                records.append(json.loads(line))
            except Exception:
                pass

    total = len(records)
    pass1 = sum(1 for r in records if r.get("status") == "pass_first_try")
    fixed = sum(1 for r in records if r.get("status") == "fixed_and_passed")
    unres = sum(1 for r in records if r.get("status") == "unresolved")

    print("==========================================")
    print(f"📊 video-prompt-compiler 实测回传总览 (共 {total} 条)")
    print("==========================================")
    print(f"- 一次通过 (pass_first_try)  : {pass1}")
    print(f"- 修复后通过 (fixed_and_passed): {fixed}")
    print(f"- 待解难题 (unresolved)      : {unres}")
    print("------------------------------------------")
    for idx, r in enumerate(records[-10:], 1):
        print(
            f"[{idx}] {r.get('date','')} | {r.get('tester','self')} | {r.get('category','')} {r.get('duration_s','')}s | "
            f"{r.get('status','')} | 问题: {r.get('issue') or '无'} -> 修法: {r.get('fix') or '无'}"
        )


def main():
    parser = argparse.ArgumentParser(description="AI 短视频提示词实测回传与自动迭代管理器")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="记录一次成片实测反馈并可选同步至翻车字典")
    p_rec.add_argument("--category", required=True, help="片型，如：留资类 / 成交GMV-餐饮 / 成交GMV-开业")
    p_rec.add_argument("--duration", type=float, default=15.0, help="片长（15~30秒）")
    p_rec.add_argument("--rate", type=float, default=0.0, help="实测语速（字/秒）")
    p_rec.add_argument(
        "--status",
        choices=["pass_first_try", "fixed_and_passed", "unresolved"],
        required=True,
        help="实测结果状态",
    )
    p_rec.add_argument("--shot", default="", help="翻车镜号，如 镜3")
    p_rec.add_argument("--issue", default="", help="翻车现象简述")
    p_rec.add_argument("--cause", default="", help="根因诊断")
    p_rec.add_argument("--fix", default="", help="已验证有效的提示词修法")
    p_rec.add_argument("--notes", default="", help="补充备注（如语速快慢主观感受、音频感受）")
    p_rec.add_argument("--tester", default="self", help="测试人标识（默认 self，朋友可填昵称）")
    p_rec.add_argument("--model", default="Wan3.0", help="视频生成模型（默认 Wan3.0）")
    p_rec.add_argument("--sync-dict", action="store_true", help="是否同时把该修法追加进本地 fixes.md字典表")
    p_rec.set_defaults(func=cmd_record)

    p_merge = sub.add_parser("merge", help="合并朋友发来的 VPC_FEEDBACK:: 回传码或 .jsonl 文件")
    p_merge.add_argument("source", help="VPC_FEEDBACK::{...} 字符串 或 .jsonl 文件路径")
    p_merge.set_defaults(func=cmd_merge)

    p_stats = sub.add_parser("stats", help="查看实测回传数据统计")
    p_stats.set_defaults(func=cmd_stats)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
