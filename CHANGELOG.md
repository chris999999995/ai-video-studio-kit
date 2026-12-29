# 版本记录

## v0.3.0

- **提示词编译器 v1.12.0**：扩展至 `Wan3.0`、`HappyWan`、`Seedance-2.5`、`MultiModal-Hua`、`Kling` 五大模型族并支持大小写及常见别名自动归一；新增 `--single-shot` 单镜补拍轻量校验（支持 1.5–15 秒四段式或纯文本单镜）、`@image1/@audio1/@video1` 多模态闭合校验与参考视频计费叠加提醒；补充 `单镜补拍`、`长口播装配`、`角落圆窗图解` 三种表现形式与 HappyWan 5 项防翻车拦截。
- **轻管家审片与回归 v2.1.0**：区分 `veto` 硬否决与 `advisory` 防漏提醒，新增 `record-note` 与 `ack`；支持同项目按 `(project, version)` 多版本回执共存、独立 MP4 `--standalone` 签收、就地订正手记平滑更新与更精准的脱敏规则（不误杀 8 位日期）。
- **动效后期与质检引擎 v2.3**：新增 `voice_deharsh.py`（1.0–3.9 kHz 窄带动态去刺耳）与 720P→1080P 微锐化；`qc_gate.py` 解耦行业合规词表（`none` / `general_ad` / `medical_hair`），支持多画幅、多帧率（23.976–60fps）、价格屏一致性校验与 `relaxed_sample` 样片模式。
- **架构可视化与文档**：新增暗色蓝图级矢量架构图 `docs/architecture.svg`、独立离线交互架构页 `docs/architecture-overview.html`，同步升级 `docs/cover.svg` 与全套自动化单测。
