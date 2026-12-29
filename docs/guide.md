# 视频制作指南

## 非技术用户

从[口播](../examples/01-talking-head-leadgen/README.md)或[创意广告](../examples/02-creative-ad/README.md)开始。说明给谁看、希望观众记住什么、已有素材和预计时长。

1. 确认拍法。先按 L0–L5 明确当前底座能力，再用一句话描述观众看见的变化。
2. 确认分镜。检查每个镜头的时长、动作、对白和衔接。
3. 生成视频。将提示词复制到你选择的平台，先看费用、计费叠加规则与素材使用范围。
4. 审片。静音看动作，闭眼听节奏，再用手机检查字幕和遮挡。

## 技术用户

在仓库根目录运行四维选卡、完整分镜校验或单镜补拍轻量校验（支持 `Wan3.0`、`HappyWan`、`Seedance-2.5`、`MultiModal-Hua`、`Kling` 五类模型族及大小写/别名归一）。第二、三条命令需要先保存自己的提示词文件。

```bash
python3 skills/video-prompt-compiler/scripts/route.py examples/01-talking-head-leadgen/job.json
python3 skills/video-prompt-compiler/scripts/validate_prompt.py prompt.md --job examples/01-talking-head-leadgen/job.json --duration 15
python3 skills/video-prompt-compiler/scripts/validate_prompt.py shot.md --single-shot --duration 5 --model "hua 2.6flash"
```

[架构总览](architecture-overview.html) · [提示词编译](../skills/video-prompt-compiler/SKILL.md) · [平台适配](../providers/README.md) · [后期装配](../tools/capability-engine/README.md) · [圆窗口播](../tools/corner-talking-head/使用说明.md) · [轻管家审片](../skills/content-review/SKILL.md)

## 后期质检与轻管家审片

- `tools/cn_douyin_kit/` v2.3 提供 JSON 驱动时间线装配、`voice_deharsh.py`（1.0–3.9 kHz 窄带动态去刺耳）与 `qc_gate.py`（可选行业合规词表、多帧率多画幅校验、0 黑帧与价格卡一致性核验）。
- `skills/content-review/` v2.1 区分 `veto` 硬否决与 `advisory` 防漏提醒，按 `(project, version)` 多版本独立签收，非动效引擎产出的独立 MP4 完成技术检查后支持 `--standalone` 签发回执。

## 本地反馈

经同意后执行 `python3 feedback/bundle_feedback.py log --summary "第二镜字幕偏慢"`。使用 `status` 查看数量，使用 `bundle` 生成本地草稿。原始记录保存在 `my-feedback/`。分享前请人工检查所有内容。

升级前备份本地反馈、素材和服务配置。使用 Git 的用户可执行 `git pull --ff-only`，使用压缩包的用户可解压到新目录。
