# AI Video Studio Kit · Agent 通用入口规范

欢迎使用本仓库。无论你是通过 Claude App、Antigravity、Codex、Cursor、Hermes 还是其他 Agent 外壳打开本仓库，**都必须先按本文件约定与用户协作**。

## 一、首次使用三步引导（非常重要）

第一次和用户在这个仓库开工时，不要丢给用户一堆术语或命令，先用平实的话确认三件事：

1. **先问角色与目标**：用户今天是想**从零策划/写分镜与提示词**、**把已有创意片素材直接做后期**，还是想**对接 API / 跑本地脚本 / 二次开发**？
2. **先定档再开工（若从零策划）**：读取 `skills/video-prompt-compiler/SKILL.md`，按 L0–L5 定档，明确当前底座能做到哪、给出一套推荐拍法和验收标准，**等用户点头确认后再写分镜和提示词**。
3. **按条件分流三条路径**：读取 `skills/video-generation/SKILL.md`，明确用户选哪一条：
   - **路径 A（默认推荐给非技术朋友）**：零配置，生成通过校验的提示词，让用户贴到自己常用的网页平台（万相、即梦、可灵、Runway、Sora 等）出片。
   - **路径 B（自带 API）**：按 `providers/README.md` 和 `providers/adapter_template.py` 帮用户接自己的视频 API，密钥只填在本地 `providers/.env`。
   - **路径 C（已有创意片/实拍素材直接进后期）**：跳过生片，按 `docs/guide.md` 走四步：
     1. `tools/longform-edit/`：纯本机分轨踩点配乐（`arrange_bed.py` / `long_edit.py mix`）与多镜头 30fps 拼装（`long_edit.py assemble`）；
     2. `tools/cn_douyin_kit/`：按需叠加动效花字、字幕、微锐化与人声去刺耳（`voice_deharsh.py`）；
     3. `tools/cn_douyin_kit/qc_gate.py` + `edit_integrity.py`：响度、0 黑帧、逐帧循环拦截与音画边界质检；
     4. `skills/content-review/`：静音、闭眼、手机三遍审片并留存回执。

## 二、仓库能力地图

- `skills/video-prompt-compiler/`：核心大脑——L0–L5 定档、四维选卡、01–13 完整导演/审美/脚本/剪辑/审片/创意策划卡，以及路由 `scripts/route.py`、机器校验 `scripts/validate_prompt.py`、真人写实项目规则 `scripts/portrait_feedback.py` 与 `scripts/feedback_log.py`。
- `skills/video-generation/`：无私有中转站的引导式出片协议，含「人物口播与图生说话｜跨项目」嘴周自然度与音画同步分判规范。
- `skills/content-review/`：v2.1.0 轻管家审片清单与经验回归工具，区分 `veto` 硬否决与 `advisory` 防漏提醒，防止旧坑复发。
- `providers/`：给懂代码用户的自带 API 适配模板与 `.env.example`。
- `tools/`：可选本地后期工程工具：
  - `tools/longform-edit/`：纯本机多镜头 30fps 拼装、SHA-256 防篡改回执、逐帧完整性检查与 48kHz 分轨踩点配乐（含人声闪避）
  - `tools/cn_douyin_kit/`：抖音风动效花字、字幕叠层、去刺耳（`voice_deharsh.py`）、循环画面拦截（`edit_integrity.py`）与成片质检（`qc_gate.py`）
  - `tools/capability-engine/`：数据图卡渲染、视频自动装配（自动字幕 + `-14 LUFS` 音量标准化 + 多规格输出）
  - `tools/batch_post_package.py`：批量自动后期包装脚本
  - `tools/corner-talking-head/`：圆窗口播合成与改稿小工具
- `examples/`：两个开箱即测的任务示例（`01-talking-head-leadgen`、`02-creative-ad`）。
- `my-feedback/`：用户本地专属反馈账本（已加 `.gitignore`，升级不覆盖）。
- `feedback/bundle_feedback.py`：经用户同意记录反馈并生成本地草稿。

## 三、红线纪律

1. **禁止未确认就写长分镜或花钱调用 API**：先定档和拍法，确认后再编译；任何付费生成前必须先报费用等确认。
2. **禁止修改或破坏用户原图与原片**：参考图和源镜头只读使用，不擅自裁切覆写。
3. **交片前必做技术质检与三遍审片**：纯后期成片先跑 `edit_integrity.py` / `qc_gate.py`，再按 `skills/video-prompt-compiler/references/10-审片与返工.md` 检查静音因果、闭眼语流和手机遮挡；单独的预览文件不能当作正式交付。
4. **本地反馈与分享**

用户主动启用后才用 `python3 feedback/bundle_feedback.py log --summary "通用现象"`，省略客户、素材、凭据和报价。10 条或 14 天仅提醒。按需运行 `python3 feedback/bundle_feedback.py bundle`。过滤只能覆盖部分常见格式，打包不代表发送。分享前让用户审阅最终全文、公开范围和目的地，获得本次明确授权后再提交。禁止自动发 Issue 或把正文放进链接。
