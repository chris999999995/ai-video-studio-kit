"""Record project review decisions without editing a shared skill."""
import argparse
import hashlib
import json
import subprocess
import shutil
import os
from pathlib import Path
import fcntl

FIELDS = ("version", "shot", "source", "observation", "change", "scope", "check", "outcome")
STATES = ("待试", "否决", "样片认可", "技术验证", "发布批准", "投放验证", "撤回")


def feedback_context(folder):
    if os.getenv("VIDEO_REVIEW_REGISTER") != "1":
        return None
    command = shutil.which("content-review")
    if not command:
        return None
    directory = folder.resolve()
    try:
        run = subprocess.run([command, "register", str(directory)], text=True,
                             capture_output=True, timeout=120, check=True)
        return json.loads(run.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"状态": "本地审片登记不可用，仅预览；请直接核对同目录 feedback.jsonl 并核销显式否决后再交付。"}


def append_review(project, record):
    if not isinstance(record, dict):
        raise ValueError("需提供一条 JSON 对象")
    for field in FIELDS:
        if not isinstance(record.get(field), str) or not record[field].strip():
            raise ValueError("缺少非空文字字段 " + field)
    if record["outcome"] not in STATES:
        raise ValueError("不支持的结果")
    folder = project.resolve(strict=True)
    skill = Path(__file__).resolve().parents[1]
    if not folder.is_dir() or folder == skill or skill in folder.parents:
        raise ValueError("请指定技能目录外的已有项目文件夹")
    line = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
    digest = hashlib.sha256(line.encode()).hexdigest()[:16]
    path = folder / "feedback.jsonl"
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+", encoding="utf8") as stream:
        fcntl.flock(fd, fcntl.LOCK_EX)
        stream.seek(0)
        for old in stream:
            if not old.endswith("\n"):
                raise ValueError("日志末行不完整，请先恢复")
            if json.loads(old) == record:
                return digest, "已存在"
        stream.write(line + "\n")
        stream.flush()
        os.fsync(fd)
    return digest, "已记录"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="项目本地复盘。必填 " + ", ".join(FIELDS)
        + "。outcome 可选 " + "、".join(STATES) + "。source 写本地索引，不含敏感值。")
    parser.add_argument("project", type=Path)
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    try:
        record = json.loads(args.record.read_text(encoding="utf8"))
        digest, status = append_review(args.project, record)
        print(digest, status)
        rule = record.get("portrait_rule")
        if rule and record["outcome"] in ("样片认可", "撤回"):
            from portrait_feedback import project_rule
            action = "revoke" if record["outcome"] == "撤回" else "apply"
            project_rule(args.project, rule, record.get("model"), record.get("model_revision"),
                         action, record["source"], event=digest)
        context = feedback_context(args.project)
        if context is not None:
            print(json.dumps(context, ensure_ascii=False))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
