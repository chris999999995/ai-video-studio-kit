# 视频制作指南

## 非技术用户

从[口播](../examples/01-talking-head-leadgen/README.md)或[创意广告](../examples/02-creative-ad/README.md)开始。说明给谁看、希望观众记住什么、已有素材和预计时长。

1. 确认拍法。先按 L0–L5 明确当前底座能力，再用一句话描述观众看见的变化。
2. 确认分镜。检查每个镜头的时长、动作、对白和衔接。
3. 生成视频。将提示词复制到你选择的平台，先看费用、计费叠加规则与素材使用范围。
4. 审片。静音看动作，闭眼听节奏，再用手机检查字幕和遮挡。

## 路径 C：已有创意片素材直接做后期

如果你已经拍好或用外部模型生好多段创意镜头，不需要再生成画面，直接按以下四步在本机完成后期：

1. **多镜头拼装与分轨踩点配乐（`tools/longform-edit/`）**
   - 有独立人声干声和背景音乐时，先跑 `python3 tools/longform-edit/long_edit.py mix bed.json plan.wav`，在 10 ms 精度上把音乐重音自动贴合画面转折点，并在人声段平滑闪避。
   - 按 `tools/longform-edit/examples/minimal_plan.json` 填好镜头顺序、起止帧与分段叙事说明，跑 `python3 tools/longform-edit/long_edit.py assemble plan.json out-v1` 输出帧精准 `preview.mp4`、防篡改回执 `receipt.json` 与 `edit-check.json`。
   - 详见 [创意片后期工具说明](../tools/longform-edit/README.md)。
2. **动效花字、微锐化与人声去刺耳（`tools/cn_douyin_kit/`）**
   - 按需使用 `douyin_overlays.py`、`camera_fx.py`、`light_glue.py` 与 `voice_deharsh.py`（1.0–3.9 kHz 窄带动态去刺耳）完成花字包装、字幕叠层与声音润色。
3. **技术质检与完整性拦截（`qc_gate.py` + `edit_integrity.py`）**
   - 运行 `python3 tools/cn_douyin_kit/qc_gate.py --mp4 out-v1/preview.mp4 --spec qc_spec.json`（在 `qc_spec.json` 中设 `"check_edit": true` 或走 `--final`），自动复核响度（`-14 LUFS`）、0 黑帧、合规词表、价格屏一致性、音画边界偏差，并拦截误用循环压测片。
4. **轻管家三遍审片与回执（`skills/content-review/`）**
   - 静音遮字看动作因果 → 闭眼听语流与踩点 → 手机实屏连播查裁切和字幕；逐条核销显式 `veto` 否决项后，再用 `--standalone` 或 `--final` 留存正式回执。

## 技术用户

在仓库根目录运行四维选卡、完整分镜校验或单镜补拍轻量校验（支持 `Wan3.0`、`HappyWan`、`Seedance-2.5`、`MultiModal-Hua`、`Kling` 五类模型族及大小写/别名归一）。第二、三条命令需要先保存自己的提示词文件。

```bash
python3 skills/video-prompt-compiler/scripts/route.py examples/01-talking-head-leadgen/job.json
python3 skills/video-prompt-compiler/scripts/validate_prompt.py prompt.md --job examples/01-talking-head-leadgen/job.json --duration 15
python3 skills/video-prompt-compiler/scripts/validate_prompt.py shot.md --single-shot --duration 5 --model "hua 2.6flash"
```

[架构总览](architecture-overview.html) · [提示词编译](../skills/video-prompt-compiler/SKILL.md) · [创意片后期](../tools/longform-edit/README.md) · [平台适配](../providers/README.md) · [后期装配](../tools/capability-engine/README.md) · [圆窗口播](../tools/corner-talking-head/使用说明.md) · [轻管家审片](../skills/content-review/SKILL.md)

## 后期质检与轻管家审片

- `tools/cn_douyin_kit/` v2.3+ 提供 JSON 驱动时间线装配、`voice_deharsh.py`（1.0–3.9 kHz 窄带动态去刺耳）、`edit_integrity.py`（逐帧解码防循环与音画边界漂移拦截）与 `qc_gate.py`（`FFMPEG_BIN` / `ffmpeg-full` 探测、可选行业合规词表、多帧率多画幅校验、0 黑帧与价格卡一致性核验）。
- `skills/content-review/` v2.1 区分 `veto` 硬否决与 `advisory` 防漏提醒，按 `(project, version)` 多版本独立签收，非动效引擎产出的独立 MP4 完成技术检查后支持 `--standalone` 签发回执。

## 本地反馈

经同意后执行 `python3 feedback/bundle_feedback.py log --summary "第二镜字幕偏慢"`。使用 `status` 查看数量，使用 `bundle` 生成本地草稿。原始记录保存在 `my-feedback/`。分享前请人工检查所有内容。

升级前备份本地反馈、素材和服务配置。使用 Git 的用户可执行 `git pull --ff-only`，使用压缩包的用户可解压到新目录。
