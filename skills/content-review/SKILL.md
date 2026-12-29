---
name: content-review
description: 做视频策划、生成、改片、审片、交付和复盘时，主动核对项目历史反馈、旧否决项与经验回归，防止同一错误重复返工。
version: 2.1.0-public
---

# 内容审片与经验回归（v2.1.0 · 单机轻管家通用版）

## 轻管家分级纪律

- **`veto`（硬否决，阻断交付）**：① 任务 `feedback.jsonl` 手记中 `outcome == "否决"` 且未被同文件后续更正覆盖；② `record-note <项目> <内容> --veto [--source <来源>]` 补记；③ `veto <编号> <理由>` 将自动捕获升级为否决。未核销的 `veto` 严格阻断 `verify` / `gate` / `release` / `close`。
- **`advisory`（防漏提醒，默认不阻断）**：自动巡检从本机聊天日志捕获的意见默认记为 `advisory`，照常进入 `register`、`preview`、`pending`、`health.json`（分列 `未处理否决` 与 `待阅提醒`）和项目反馈索引供查漏，但不硬阻断轻管家交付。核阅后可用 `ack <编号> <不少于8字说明>` 或 `ack --project <项目> <不少于8字说明>` 标为 `已阅`（否决项不可直接 `ack`）。

## 什么时候必须用

1. **新片策划 / 分镜前**：先读当前任务目录里的 `feedback.jsonl`（如有）和 `skills/video-prompt-compiler/references/11-案例与反馈.md`，把以前被否决过的镜头、语速、口癖、文字遮挡问题列成前置禁令。同时支持一级项目目录与二级项目容器（`client-projects/<项目名>` 或 `业务项目/<项目名>`），自动跳过系统运维目录（`ops-system`、`系统运维`）。
2. **成片交付前**：按 `skills/video-prompt-compiler/references/10-审片与返工.md` 执行三遍审片（静音遮字看动作因果 → 闭眼听语流停顿 → 手机实屏连播查裁切和字幕），确认无旧坑复发再交片。
3. **每次修改、翻车或做出好片后**：经同意后用 `skills/video-prompt-compiler/scripts/feedback_log.py` 记录版本、范围、否决原因与复验结果；就地订正手记行时平滑归档旧记录、不锁死项目。
4. **多版本并行签收与独立 MP4 交付**：签收按 `(project, version)` 独立落账，同项目 `v1`、`v2` 回执互不覆盖且永久共存；非动效引擎产出的独立 MP4 完成技术检查后可传 `--standalone` 签发回执。

## 配套参考与脚本

- 交付复核清单：[references/交付复核.md](references/交付复核.md)
- 经验管理说明：[references/经验管理.md](references/经验管理.md)
- 单机追踪、轻管家核销与回归测试脚本位于 `scripts/`（`review.py`、`decisions.py`、`lessons.py`、`capture.py`、`peer.py`、`install.py`）。

## 本地反馈与分享

用户主动启用后才用 `python3 feedback/bundle_feedback.py log --summary "通用现象"`，省略客户、素材、凭据和报价。10 条或 14 天仅提醒。按需运行 `python3 feedback/bundle_feedback.py bundle`。过滤只能覆盖部分常见格式，打包不代表发送。分享前让用户审阅最终全文、公开范围和目的地，获得本次明确授权后再提交。禁止自动发 Issue 或把正文放进链接。
