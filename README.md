![AI Video Studio Kit](docs/cover.svg)

一套 AI 视频制作工具，涵盖 L0–L5 定档策划、四维选卡、多模型提示词校验、纯本机多镜头拼装与踩点配乐、声画后期质检与轻管家审片。

[口播示例](examples/01-talking-head-leadgen/README.md)　 ·　 [创意广告](examples/02-creative-ad/README.md)　 ·　 [创意片后期](tools/longform-edit/README.md)　 ·　 [模型接入](providers/README.md)　 ·　 [使用指南](docs/guide.md)　 ·　 [交互式架构图](docs/architecture-overview.html)

![Production Architecture](docs/architecture.svg)

## 非技术用户

[下载并解压项目](https://github.com/chris999999995/ai-video-studio-kit/archive/refs/heads/main.zip)，用支持本地文件的 AI 助手打开文件夹，按你手头的情况任选一条开场白：

**从零策划一条短片**

> 先读 AGENTS.md。为第一次手冲咖啡的人策划一条 15 秒竖屏短片。只有一张桌子、滤杯和玻璃壶。请先给我看拍法。

| 时间 | 画面 | 声音 |
| --- | --- | --- |
| 0–4 秒 | 第一滴咖啡落入玻璃壶 | 只留水滴声 |
| 4–10 秒 | 俯拍壶嘴绕圈，咖啡粉缓缓隆起 | “从中间开始，慢慢绕一圈。” |
| 10–15 秒 | 拉远，端起玻璃壶迎向晨光 | “明早，给自己冲一杯。” |

确认拍法后，助手会按所选模型编写提示词。生成视频需要另选平台，可能产生费用。

**已有创意片素材，直接做后期（路径 C）**

> 先读 AGENTS.md 和 docs/guide.md 的「路径 C」。我手里已经有多段创意片镜头和配乐/旁白素材，放在这个文件夹里，请先帮我排拼装与踩点配乐计划，再走动效包装、质检和审片。

## 技术用户

克隆仓库后可运行四维选卡、单镜预检（覆盖 `Wan3.0`、`HappyWan`、`Seedance-2.5`、`MultiModal-Hua`、`Kling` 五类模型族与 `@image1/@audio1/@video1` 多模态闭合校验），或直接进入纯本机创意片多镜头拼装与质检：

```bash
git clone https://github.com/chris999999995/ai-video-studio-kit.git
cd ai-video-studio-kit

# 策划与提示词校验
python3 skills/video-prompt-compiler/scripts/route.py examples/02-creative-ad/job.json
python3 skills/video-prompt-compiler/scripts/validate_prompt.py shot.md --single-shot --duration 5 --model "hua 2.6flash"

# 路径 C：纯本机分轨踩点配乐 + 多镜头拼装 + 完整性与成片质检
python3 tools/longform-edit/long_edit.py mix path/to/bed.json path/to/plan.wav
python3 tools/longform-edit/long_edit.py assemble path/to/plan.json path/to/out-v1
python3 tools/cn_douyin_kit/qc_gate.py --mp4 path/to/out-v1/preview.mp4 --spec path/to/qc_spec.json
```

---

[版本记录](CHANGELOG.md)　 ·　 [参与改进](CONTRIBUTING.md)　 ·　 [MIT](LICENSE)
