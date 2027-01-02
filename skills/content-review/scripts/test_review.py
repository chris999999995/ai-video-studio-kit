"""Run python3 -B test_review.py. Synthetic fixtures only. No installation or network."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().with_name("review.py")


def check(ok, label):
    if not ok:
        raise AssertionError(label)


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def lines(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Sandbox:
    def __init__(self, tmp, project, sid, prebound=False):
        self.h = Path(tmp)
        self.project = project
        self.work = self.h / "Documents/video-projects" / project
        self.r = self.h / ".local/share/content-review"
        for folder in self.work, self.r:
            folder.mkdir(parents=True)
        save(self.r / "config.json", dict(since=0, projects={project: [sid]} if prebound else {}))
        self.src = self.transcript(sid)
        self.local = self.r / "projects" / project / "feedback.jsonl"
        self.public = self.work / "01-派工交付/反馈巡检-local/feedback.jsonl"
        self.health = self.r / "health.json"
        self.asset = self.h / "sample.bin"
        self.measure = self.h / "measure.json"
        self.proof = self.h / "review.json"

    def transcript(self, sid):
        p = self.h / ".gemini/antigravity/brain" / sid / ".system_generated/logs/transcript_full.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def run(self, *args, reject=None):
        env = dict(HOME=str(self.h), TMPDIR=str(self.h), PATH="/usr/bin:/bin", PYTHONUTF8="1")
        result = subprocess.run([sys.executable, "-B", SCRIPT, *args], cwd=self.h,
                                env=env, capture_output=True, timeout=40)
        if reject:
            check(result.returncode == 2 and reject.encode() in result.stderr,
                  args[0] + " 未按预期拦截 " + reject)
        else:
            check(result.returncode == 0, args[0] + " 返回 " + str(result.returncode))
        return result.stdout

    def decision(self, op, reject=None, version="sample-1"):
        dest = self.h / op
        args = [dest] if op in ("release", "close") else []
        if args:
            check(not dest.exists(), "目标已存在")
        self.run(op, self.project, version, self.asset, self.proof, *args, reject=reject)
        if args:
            check(dest.is_dir() == (not reject), "交付目录状态异常")

    def replay(self, cases):
        check(len(cases) == 5 and not (self.r / "ledger.sqlite").exists(), "起点必须为空账本")
        self.src.write_text("".join(json.dumps(entry) + "\n" for entry in cases))
        self.run("scan")
        rows = lines(self.local)
        ids = [r["feedback_id"] for r in rows]
        check(len(set(ids)) == len(rows) == 5 and all(r["review_state"] == "待核" for r in rows),
              "五条反馈须独立待核")
        check([int(r["source"].split("#")[-1]) for r in rows] == [c["step_index"] for c in cases],
              "短评或来源次序异常")
        projected = lines(self.public)
        check([r["feedback_id"] for r in projected] == ids and read(self.health)["补记或重建"] == 5,
              "项目未逐条补记")
        self.run("scan")
        self.run("audit")
        check(read(self.health)["补记或重建"] == 0 and lines(self.local) == rows
              and lines(self.public) == projected, "重跑重复或改写")
        self.public.unlink()
        self.local.unlink()
        self.run("scan")
        check(lines(self.local) == rows and lines(self.public) == projected
              and read(self.health)["补记或重建"] == 5, "项目及本机副本重建失败")
        self.asset.write_bytes(b"example asset")
        save(self.proof, {})
        self.run("preview")
        self.decision("release", "未复核")
        self.decision("close", "未复核")
        return rows

    def submit(self, data, report, reject=None):
        save(self.measure, report)
        save(self.proof, dict(data, reviewed=time.time(), measurements_sha256=digest(self.measure)))
        self.decision("verify", reject)


def step(i, t, stamp):
    return dict(type="USER_INPUT", step_index=i, created_at=stamp + i, content=t)


def exercise(s):
    ts = time.time() - 600
    notes = ["纸鸢样片这个镜头微笑太早", "再晚一点", "不要这版，恢复原来的表情",
             "更正，保留新版，听到提示再微笑", "片尾价卡价格不对"]
    rows = s.replay([step(i, t, ts) for i, t in enumerate(notes)])
    check([r["observation"] for r in rows] == notes, "短追评、否决或更正丢失")
    print("PASS 合成 5/5 自动归属、短评与更正保留、幂等、双投影重建、预览可用，待核拦截交付和结案")

    manual = s.work / "01-派工交付/测试任务/feedback.jsonl"
    manual.parent.mkdir()
    save(manual, dict(source=rows[0]["source"], observation=notes[0], outcome="否决"))
    original = manual.read_bytes()
    s.run("register", manual.parent)
    check(read(s.health)["已有关联"] == 1 and sum(r["recorded_elsewhere"] for r in lines(s.public)) == 1,
          "未识别已有反馈")
    s.public.unlink()
    s.run("scan")
    check(read(s.health)["补记或重建"] == 4 and manual.read_bytes() == original,
          "手工记录被覆盖或计为新增")
    print("PASS 识别手工登记 1 条，仅补余下 4 条，保留原否决")

    other = "木船样片"
    (s.work.parent / other).mkdir()
    save(s.transcript("different"), step(1, other + "镜头里的配音太慢了", ts + 30))
    s.run("scan")
    check(read(s.health)["未处理"].get(other) == 1, "未捕获另一项目")
    ids = [r["feedback_id"] for r in rows]
    common = dict(project=s.project, version="sample-1", sha256=digest(s.asset))
    items = {r["feedback_id"]: dict(source=r["source"], decision="已核对", change="已对照该镜头复核动作与标价")
             for r in rows}
    items[ids[2]].update(decision="已被更正", by=ids[3])
    data = dict(common, maker="demo-a", reviewer="demo-b", decision="通过", items=items,
                measurements=s.measure.name)
    observations = {uid: dict(shot="B" if i == 4 else "A", at=i+1,
                              result="测量表中动作次序及价格一致", check="price" if i == 4 else "reaction")
                    for i, uid in enumerate(ids)}
    timing = dict(trigger=1, notice=2, action=3, smile=4, shutter=5)
    price = dict(approved=12, card=12, speech=12, subtitle=12, hidden=12)
    report = dict(common, passed=True, observations=observations, checks=dict(reaction=timing, price=price))
    s.submit(dict(data, reviewer="DEMO-A"), report, "自签")
    items[ids[2]]["by"] = ids[0]
    s.submit(data, report, "后续更正")
    items[ids[2]]["by"] = ids[3]
    timing["smile"] = 0.5
    s.submit(data, report, "时间次序")
    timing["smile"] = 4
    price["hidden"] = 13
    s.submit(data, report, "价格")
    price["hidden"] = 12
    check(all(r["review_state"] == "待核" for r in lines(s.local)), "失败复核导致部分签收")
    print("PASS 模拟自签、错误更正关系、提前微笑、隐藏价格冲突逐项拦截")

    s.submit(data, report)
    s.decision("gate")
    s.decision("close")
    s.decision("release")
    delivered = s.h / "release" / s.asset.name
    check(delivered.read_bytes() == s.asset.read_bytes() and not (s.h / "close" / s.asset.name).exists(),
          "结案与交付混淆")
    for op in ("close", "release"):
        receipt = read(s.h / op / "receipt.json")
        check(receipt["mode"] == op and receipt["ids"] == sorted(ids), "回执范围不符")
    check(read(s.health)["未处理"].get(other) == 1, "其他项目被误签")
    print("PASS 模拟逐条复核、结案和交付成功，另一项目待核未误阻或误签")

    s.decision("gate", "版本", version="sample-2")
    s.run("scan")
    check(read(s.health)["回执"] == {"有效": 2}, "完整回执被误判失效")
    delivered.write_bytes(b"changed copy")
    s.run("scan")
    check(read(s.health)["回执"] == {"有效": 1, "需重验": 1}, "已交副本变更未单独触发回执失效")
    save(s.h / "close" / "receipt.json", {})
    s.run("scan")
    check(read(s.health)["回执"] == {"需重验": 2}, "被修改的回执仍有效")
    source = s.src.read_bytes()
    s.src.unlink()
    s.decision("gate", "来源")
    check(read(s.health)["丢失会话"], "未报告缺失会话")
    s.src.write_bytes(source)
    s.decision("gate", "未复核")
    s.submit(data, report)
    s.decision("gate")
    manual.unlink()
    s.decision("gate", "反馈文件异常")
    manual.write_bytes(original)
    s.submit(data, report)
    for path in (s.measure, s.proof, s.asset):
        before = path.read_bytes()
        path.write_bytes(before + b"\n")
        s.decision("gate", "未复核")
        check(all(r["review_state"] == "待核" for r in lines(s.local)), "证据变化后未重开")
        path.write_bytes(before)
        s.submit(data, report)
    expired = dict(read(s.proof), reviewed=time.time() - 8*86400)
    save(s.proof, expired)
    s.decision("verify", "过期")
    print("PASS 版本不符、来源丢失、手记丢失、回执及交付副本损坏、测量、复核单和成品变化、过期复核均被识别")


def test_scoping():
    import peer
    with tempfile.TemporaryDirectory() as tmp:
        s=Sandbox(tmp,"极地科考","ambient")
        ts=time.time()-5
        save(s.src,step(0,"极地科考这版配音太慢了，请改快一点",ts))
        save(s.transcript("ops"),step(0,"极地科考视频工具怎样从 GitHub 安装，看看架构图",ts))
        s.run("audit")
        check(len(lines(s.local))==1 and lines(s.local)[0]['source'].endswith("#0"),"配音或工具误判")
        uid=lines(s.local)[0]['feedback_id']
        peer.save(s.r,"primary",{"stamp":time.time(),"projects":{peer.key(s.project):[peer.key(uid)]}})
        check(peer.pending(s.r,"secondary",s.project,[uid]),"同编号异机不得代签")
        check(not peer.pending(s.r,"secondary","别的项目",[]),"跨项目误阻")
        print("PASS 配音识别、工具讨论过滤、另一机同编号待核也阻断")


def test_light_steward_v210():
    import peer, sqlite3
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        base = h / "Documents/video-projects"
        r = h / ".local/share/content-review"
        r.mkdir(parents=True)
        save(r / "config.json", dict(since=0, projects={}))

        # 1. 二级商单目录 业务项目/茶器样片 + 空顶层同名残留目录 + 纯系统运维目录排除
        biz_proj = base / "业务项目/茶器样片"
        task_dir = biz_proj / "01-派工交付/任务A"
        task_dir.mkdir(parents=True)
        (base / "茶器样片").mkdir(parents=True)  # 空残留顶层目录，应优先定位到 业务项目/茶器样片
        for sys_dir in ("系统运维", "ops-system"):
            d = base / sys_dir
            d.mkdir(parents=True)
            (d / "readme.md").write_text("sys\n", encoding="utf-8")

        def run(*args, reject=None):
            env = dict(HOME=str(h), TMPDIR=str(h), PATH="/usr/bin:/bin", PYTHONUTF8="1")
            res = subprocess.run([sys.executable, "-B", SCRIPT, *args], cwd=h,
                                 env=env, capture_output=True, timeout=40)
            if reject:
                check(res.returncode == 2 and reject.encode() in res.stderr,
                      args[0] + " 未按预期拦截 " + reject + " stderr=" + res.stderr.decode("utf-8", "replace"))
            else:
                check(res.returncode == 0,
                      args[0] + " 返回 " + str(res.returncode) + " stderr=" + res.stderr.decode("utf-8", "replace"))
            return res.stdout.decode("utf-8")

        # 禁止把容器目录 业务项目 本身登记为项目
        run("register", str(base / "业务项目"), reject="登记路径错误")
        reg = json.loads(run("register", str(task_dir)))
        check(reg["project"] == "茶器样片", "二级商单项目名解析错误: " + str(reg))
        check("/业务项目/茶器样片/01-派工交付/反馈巡检-local/feedback.jsonl" in reg["log"],
              "二级商单巡检投影路径错误: " + reg["log"])

        # 2. 日常工程闲聊与无上下文短句过滤 + 精确匹配 session-<uuid> 手记 + 脱敏不误杀日期/文档号
        ts = time.time() - 300
        uuid_sid = "0383788b-cc9b-47ee-aac5-8d514e1507f6"
        agy_log = h / ".gemini/antigravity/brain" / uuid_sid / ".system_generated/logs/transcript_full.jsonl"
        agy_log.parent.mkdir(parents=True, exist_ok=True)
        entries = [
            step(0, "把 ai-video-studio-kit 上传github，给我派工词，更新 AGENTS.md", ts),
            step(1, "系统运维这个配音测试不用理会", ts + 1),
            step(2, "茶器样片片头字幕节奏太快了，20261229 这版需要调一下", ts + 2),
            step(3, "建好了", ts + 3),
            step(4, "先看这个吧", ts + 4),
            step(5, "再慢一点", ts + 5),
            step(6, "换掉", ts + 7200),  # 超过 1800s 且未 bind，不应误抓
            step(7, "关于 AGENTS.md，对了第2镜口型稍微有点偏", ts + 8),  # NEG 但命中具体镜头修改词，应捕获
        ]
        agy_log.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8")
        # 同时验证 Codex cwd 落在二级目录时自动归属到 茶器样片
        codex_log = h / ".codex/sessions/codex-biz.jsonl"
        codex_log.parent.mkdir(parents=True, exist_ok=True)
        codex_rows = [
            dict(type="session_meta", payload=dict(id="11111111-2222-3333-4444-555555555555", source="cli", cwd=str(task_dir))),
            dict(type="response_item", timestamp=ts + 10, payload=dict(role="user", id="m1", content="这段口播气口可以再紧凑一点")),
        ]
        codex_log.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in codex_rows), encoding="utf-8")

        run("audit")
        local_rows = lines(r / "projects/茶器样片/feedback.jsonl")
        obs = [x["observation"] for x in local_rows]
        check(len(local_rows) == 4, "过滤与归属条数不符: " + str(obs))
        check(any("20261229" in o for o in obs), "日期 20261229 被误脱敏: " + str(obs))
        check(all("建好了" not in o and "先看这个吧" not in o and "ai-video-studio-kit" not in o and "换掉" not in o for o in obs),
              "闲聊或无上下文短句未被过滤: " + str(obs))
        check(not (r / "projects/系统运维/feedback.jsonl").exists(), "纯系统运维目录 系统运维 被误抓")
        check(all(x["level"] == "advisory" for x in local_rows), "自动捕获应默认为 advisory")
        health = read(r / "health.json")
        check(health["待阅提醒"].get("茶器样片") == 4 and not health["未处理否决"].get("茶器样片"),
              "health 分级计数错误: " + str(health))
        print("PASS 二级商单目录识别、系统目录排除、闲聊/短句过滤、20261229 不误脱敏")

        # 3. 手记含 20261229 / 外部文档号 + session-<uuid> 关联 + 就地编辑手记不锁死项目
        manual = task_dir / "feedback.jsonl"
        feishu_note = dict(
            source="session-" + uuid_sid,
            observation="20261229 协作文档 doxcnAbCdEfGhIjKlMnOpQrStUvWxYz https://example.com/docx/abc123456789 同步核对",
            outcome="待试",
        )
        standalone_note = dict(
            source="desk-manual-1",
            observation="20261229 任务A 文档号 doxcnAbCdEfGhIjKlMnOpQrStUvWxYz 片尾口播提醒",
            change="保留核查",
            outcome="待试",
        )
        manual.write_text(json.dumps(feishu_note, ensure_ascii=False) + "\n" +
                          json.dumps(standalone_note, ensure_ascii=False) + "\n", encoding="utf-8")
        run("audit")
        pub_rows = lines(biz_proj / "01-派工交付/反馈巡检-local/feedback.jsonl")
        # session-<uuid> 命中了来自 agy_log 的 3 条记录
        check(sum(1 for x in pub_rows if x.get("recorded_elsewhere") and x["source"].startswith("agy-")) == 3,
              "session-<uuid> 未匹配到对应会话记录")
        local_rows = lines(r / "projects/茶器样片/feedback.jsonl")
        manual_items = [x for x in local_rows if x["source"].endswith("#manual")]
        check(len(manual_items) == 1 and "20261229" in manual_items[0]["observation"]
              and "doxcnAbCdEfGhIjKlMnOpQrStUvWxYz" in manual_items[0]["observation"]
              and "敏感" not in manual_items[0]["observation"],
              "手记日期或文档号被误杀: " + str(manual_items))
        # 验证真实敏感信息依然被脱敏
        secret_note = json.loads(run("record-note", "茶器样片",
                                     "测试脱敏手机号 13812345678 和邮箱 test@example.com 以及 key sk-1234567890abcdef"))
        local_after_secret = {x["feedback_id"]: x for x in lines(r / "projects/茶器样片/feedback.jsonl")}
        s_obs = local_after_secret[secret_note["id"]]["observation"]
        check("13812345678" not in s_obs and "test@example.com" not in s_obs and "sk-1234567890abcdef" not in s_obs
              and "〔敏感已脱敏〕" in s_obs, "真实凭据未正确脱敏: " + s_obs)

        # 编辑 manual 的 standalone_note（改错别字）-> 不应锁死项目，旧 #manual 项平滑归档为 排除
        standalone_note["observation"] = "20261229 任务A 文档号 doxcnAbCdEfGhIjKlMnOpQrStUvWxYz 片尾口播提醒（已订正错字）"
        manual.write_text(json.dumps(feishu_note, ensure_ascii=False) + "\n" +
                          json.dumps(standalone_note, ensure_ascii=False) + "\n", encoding="utf-8")
        run("audit")
        health = read(r / "health.json")
        check(not health["项目异常"], "编辑 feedback.jsonl 导致项目被锁死: " + str(health["项目异常"]))
        local_by_id = {x["feedback_id"]: x for x in lines(r / "projects/茶器样片/feedback.jsonl")}
        check(local_by_id[manual_items[0]["feedback_id"]]["review_state"] == "排除",
              "旧手记行未平滑归档")
        print("PASS session-<uuid> 关联、真实凭据脱敏、编辑手记平滑更新不锁死项目")

        # 4. 轻管家交付：advisory 提醒不阻断 v1 交片（无 measurements，items 可空），MP4 --standalone 可直交
        v1 = h / "v1.mp4"
        v1.write_bytes(b"fake-mp4-content-v1")
        proof_v1 = h / "proof_v1.json"
        save(proof_v1, dict(
            project="茶器样片", version="v1", sha256=digest(v1),
            maker="maker-a", reviewer="reviewer-b", reviewed=time.time(),
            decision="通过", items={},
        ))
        run("verify", "茶器样片", "v1", str(v1), str(proof_v1))
        run("gate", "茶器样片", "v1", str(v1), str(proof_v1))
        # 不带 --standalone 且无技术检查环境变量时，MP4 仍被拦截
        run("release", "茶器样片", "v1", str(v1), str(proof_v1), str(h / "out_v1_fail"), reject="MP4")
        # 带 --standalone 直交成功
        run("release", "茶器样片", "v1", str(v1), str(proof_v1), str(h / "out_v1"), "--standalone")
        rec_v1 = read(h / "out_v1/receipt.json")
        check(rec_v1["steward_mode"] == "light" and rec_v1["technical_gate"] == "standalone",
              "v1 回执字段不符: " + str(rec_v1))

        # 测试 ack 一键标已阅
        ack_res = json.loads(run("ack", "--project", "茶器样片", "已逐条核对当前所有自动提醒事项并确认无需改动"))
        check(ack_res["acked"] >= 4, "ack 批量已阅失败: " + str(ack_res))
        local_after_ack = lines(r / "projects/茶器样片/feedback.jsonl")
        check(any(x["review_state"] == "已阅" and x["outcome"] == "已核对" for x in local_after_ack),
              "已阅状态投影错误")

        # 5. --veto 与手记 否决 严格阻断 v2 交片，直至在精简复核单核销；同项目 v1/v2 两份回执共存有效
        veto_res = json.loads(run("record-note", "茶器样片", "第3镜产品露出太短，不要这版必须重剪", "--veto", "--source", "审片会纪要"))
        inbox_file = r / "inbox/manual-notes.jsonl"
        check(inbox_file.exists() and (inbox_file.stat().st_mode & 0o777) == 0o600, "inbox 补记文件权限不是 0600")
        check(veto_res["level"] == "veto", "record-note --veto 未标为 veto")
        # 否决项不可直接 ack
        run("ack", veto_res["id"], "试图直接跳过否决项的说明文字", reject="否决项不可直接标已阅")

        # 再通过任务手记写入一条 outcome="否决"
        veto_manual = dict(source="desk-veto-2", observation="片尾价格文案有错字", change="更正价格文案", outcome="否决")
        with manual.open("a", encoding="utf-8") as f:
            f.write(json.dumps(veto_manual, ensure_ascii=False) + "\n")
        run("audit")
        health = read(r / "health.json")
        check(health["未处理否决"].get("茶器样片") == 2, "未处理否决数应为 2: " + str(health["未处理否决"]))
        veto_ids = sorted(x["feedback_id"] for x in lines(r / "projects/茶器样片/feedback.jsonl")
                          if x["level"] == "veto" and x["review_state"] == "待核")
        check(len(veto_ids) == 2 and veto_res["id"] in veto_ids, "待核否决 ID 清单错误")

        v2 = h / "v2.mp4"
        v2.write_bytes(b"fake-mp4-content-v2")
        proof_v2 = h / "proof_v2.json"
        # 空 items 必须被否决项阻断
        save(proof_v2, dict(
            project="茶器样片", version="v2", sha256=digest(v2),
            maker="maker-a", reviewer="reviewer-b", reviewed=time.time(),
            decision="通过", items={},
        ))
        run("verify", "茶器样片", "v2", str(v2), str(proof_v2), reject="否决项")
        # 逐条核销 2 条 veto（无需 measurements）
        save(proof_v2, dict(
            project="茶器样片", version="v2", sha256=digest(v2),
            maker="maker-a", reviewer="reviewer-b", reviewed=time.time(),
            decision="通过",
            items={uid: dict(decision="已修复", change="已重剪第3镜并修正片尾价格文案") for uid in veto_ids},
        ))
        run("verify", "茶器样片", "v2", str(v2), str(proof_v2))
        run("gate", "茶器样片", "v2", str(v2), str(proof_v2))
        run("release", "茶器样片", "v2", str(v2), str(proof_v2), str(h / "out_v2"), "--standalone")

        # scan 后 v1 和 v2 两份回执均保持 有效！
        run("scan")
        run("audit")
        health = read(r / "health.json")
        recs = json.loads(run("receipts", "茶器样片"))
        check(len(recs) == 2 and all(x["state"] == "有效" for x in recs),
              "同项目 v1/v2 双回执未同时保持有效: " + str(recs))
        check(health["回执"] == {"有效": 2}, "health 回执统计异常: " + str(health["回执"]))

        # 验证 peer.refresh 仅把 veto 放入阻断集、advisory 仅放提醒集
        adv2 = json.loads(run("record-note", "茶器样片", "下个版本可以试试更明亮的配色"))
        with sqlite3.connect(str(r / "ledger.sqlite")) as conn:
            conn.row_factory = sqlite3.Row
            peer.refresh(r, conn, "secondary", set())
        p_data = peer.get(r, "secondary")
        check(not p_data["projects"].get(peer.key("茶器样片")), "advisory 误进入对端阻断集")
        check(peer.key(adv2["id"]) in p_data.get("advisory", {}).get(peer.key("茶器样片"), []),
              "advisory 未进入对端提醒集")
        # 升级为 veto 后进入阻断集
        run("veto", adv2["id"], "配色太暗必须改亮")
        with sqlite3.connect(str(r / "ledger.sqlite")) as conn:
            conn.row_factory = sqlite3.Row
            peer.refresh(r, conn, "secondary", set())
        p_data2 = peer.get(r, "secondary")
        check(peer.key(adv2["id"]) in p_data2["projects"].get(peer.key("茶器样片"), []),
              "veto 未进入对端阻断集")
        print("PASS 轻管家模式：advisory 不阻断、veto 严格阻断、record-note/ack/veto、--standalone MP4、同项目 v1/v2 双回执共存有效")


def test_review():
    test_scoping()
    test_light_steward_v210()
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Sandbox(tmp, "纸鸢样片", "synthetic"))


class ReviewSuite(unittest.TestCase):
    def test_scoping(self):
        test_scoping()

    def test_light_steward_v210(self):
        test_light_steward_v210()

    def test_full_exercise(self):
        with tempfile.TemporaryDirectory() as tmp:
            exercise(Sandbox(tmp, "纸鸢样片", "synthetic"))


if __name__ == "__main__":
    unittest.main()
