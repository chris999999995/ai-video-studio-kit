# 版本记录

## v0.4.0

- **纯本机创意片多镜头拼装与踩点配乐（`tools/longform-edit/`）**：新增 `arrange_bed.py`（48 kHz 立体声分轨配乐、10 ms 重音点自动贴合与人声闪避 ducking）与纯本机命令行 `long_edit.py`（`mix` / `assemble` / `verify`，30fps 帧精准解码校验缓存、SHA-256 防篡改回执与 `edit_integrity` 自动拦截），配套虚构示例计划 JSON 与离线单测，零远程主机依赖。
- **剪辑完整性与质检增强（`tools/cn_douyin_kit/`）**：新增 `edit_integrity.py`（逐帧 MD5 解码检查音画边界漂移、分段叙事时长与整段循环压测片拦截）；升级 `qc_gate.py` 支持 `FFMPEG_BIN` / `ffmpeg-full` 自动探测并接入 `edit_integrity` 复核。
- **最新技能迭代**：同步提示词编译器 v1.12.9（新增 `portrait_feedback.py` 真人写实项目级决策账本、`validate_prompt.py --portrait-out` 与 `speech_pace: "natural"` 自然语速档）；在 `skills/video-generation/SKILL.md` 补充「人物口播与图生说话｜跨项目」嘴周自然度与音画同步分判规范。
- **路径 C 创意片后期最短指引**：在 `README.md`、`AGENTS.md` 与 `docs/guide.md` 补充「已有创意片素材直接进后期」四步操作路径（拼装踩点 → 花字调色去刺耳 → 质检拦截 → 三遍审片）。

## v0.3.0

- **提示词编译器 v1.12.0**：扩展至 `Wan3.0`、`HappyWan`、`Seedance-2.5`、`MultiModal-Hua`、`Kling` 五大模型族并支持大小写及常见别名自动归一；新增 `--single-shot` 单镜补拍轻量校验（支持 1.5–15 秒四段式或纯文本单镜）、`@image1/@audio1/@video1` 多模态闭合校验与参考视频计费叠加提醒；补充 `单镜补拍`、`长口播装配`、`角落圆窗图解` 三种表现形式与 HappyWan 5 项防翻车拦截。
- **轻管家审片与回归 v2.1.0**：区分 `veto` 硬否决与 `advisory` 防漏提醒，新增 `record-note` 与 `ack`；支持同项目按 `(project, version)` 多版本回执共存、独立 MP4 `--standalone` 签收、就地订正手记平滑更新与更精准的脱敏规则（不误杀 8 位日期）。
- **动效后期与质检引擎 v2.3**：新增 `voice_deharsh.py`（1.0–3.9 kHz 窄带动态去刺耳）与 720P→1080P 微锐化；`qc_gate.py` 解耦行业合规词表（`none` / `general_ad` / `medical_hair`），支持多画幅、多帧率（23.976–60fps）、价格屏一致性校验与 `relaxed_sample` 样片模式。
- **架构可视化与文档**：新增暗色蓝图级矢量架构图 `docs/architecture.svg`、独立离线交互架构页 `docs/architecture-overview.html`，同步升级 `docs/cover.svg` 与全套自动化单测。
