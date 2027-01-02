"""Project-scoped, explicit portrait decisions. No raw conversation goes to a provider."""
import argparse
import fcntl
import json
from pathlib import Path

BASE = "眼平手机主摄视角，保持自然交谈距离，人物居中，背景环境可辨。光线来自现场窗户或顶灯，肤色随环境自然变化，保留本人眼睑、眉高、嘴角的细微左右差异和真实皮肤纹理。像对身旁同事说话，嘴唇随发音轻松开合，重音由眼神和停顿表达。"
OPTIONS = {
    "quiet_mouth": "嘴角放松，下颌小幅运动，脸颊柔和，句间自然合唇换气。",
    "ambient": "面部两侧自然受光有明暗差，现场墙面和地面轻微反光落在衣领与下颌。",
    "natural_pace": "",
}


def ledger(folder):
    return Path(folder).resolve() / "portrait-feedback.jsonl"


def decisions(folder, model, revision):
    path = ledger(folder)
    active = {}
    if path.exists():
        with path.open() as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            for line in f:
                row = json.loads(line)
                if row["model"] in ("*", model):
                    key = (row["model"], row["revision"], row["rule"])
                    if row["action"] == "apply":
                        active[key] = row["evidence"]
                    elif row["action"] == "revoke":
                        active.pop(key, None)
    selected = set()
    review = set()
    for _, version, rule in active:
        if version in ("*", revision):
            selected.add(rule)
        else:
            review.add(rule)
    return sorted(selected), sorted(review - selected)


def compile_prompt(text, profile):
    marker = "【全局约束】"
    if text.count(marker) != 1:
        raise ValueError("真人提示词需有唯一的【全局约束】段")
    additions = [BASE] + [OPTIONS[k] for k in profile["rules"]]
    instructions = "".join(x for x in additions if x and x not in text)
    if not instructions:
        return text
    return text.replace(marker, marker + "\n" + instructions, 1)


def project_rule(folder, rule, model, revision, action, evidence, event=None):
    if rule not in OPTIONS or action not in ("apply", "revoke"):
        raise ValueError("未登记的口播经验")
    if not model or not revision or not evidence.strip():
        raise ValueError("需要模型、版本与反馈来源")
    if rule != "natural_pace" and (revision in ("*", "unknown") or model == "*"):
        raise ValueError("模型修正需指定模型和具体版本")
    path = ledger(folder)
    row = dict(rule=rule, model=model, revision=revision, action=action, evidence=evidence)
    if event:
        row["event"] = event
    with path.open("a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        records = [json.loads(line) for line in f]
        if event and any(item.get("event") == event for item in records):
            return path
        matches = [r for r in records if all(r[k] == row[k] for k in ("model","revision","rule"))]
        if not matches or matches[-1] != row:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("action", choices=["apply", "revoke"])
    parser.add_argument("rule", choices=list(OPTIONS))
    parser.add_argument("--model", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--evidence", required=True)
    args = vars(parser.parse_args())
    print(project_rule(**args))
