# 纯本机创意多镜头拼装与分轨踩点配乐（`tools/longform-edit/`）

适合**已经拍好或生好多段创意镜头素材**、想在本机把画面按节拍拼成帧精准成片的朋友（路径 C 后期第一步）。

全部在本机运行，不依赖任何远程服务器或云端生片接口。

## 包含文件

- `arrange_bed.py`：48 kHz 立体声分轨配乐核心库——在 10 ms 精度上自动搜索音乐重音点贴合你给的画面锚点（`anchors`），并在人声响起时平滑闪避（ducking）约 48%。
- `long_edit.py`：纯本机命令行入口，提供三个子命令：
  1. `mix`：按 JSON 分轨配置调用 `arrange_bed.py` 输出 48 kHz 立体声混音 `mix.wav` 和踩点报告；
  2. `assemble`：按 `plan.json` 逐镜 30fps（可自定义分辨率/帧率）裁剪缩放、做帧级解码校验并写入本机缓存，无缝拼接成 `preview.mp4`，自动生成 SHA-256 防篡改回执 `receipt.json`，并调用 `tools/cn_douyin_kit/edit_integrity.py` 检查音画漂移、分段叙事完整性及误用循环压测片；
  3. `verify`：核对已有 `output/receipt.json`，确认成片、计划、音轨和全部源镜头未被篡改。
- `examples/minimal_plan.json`、`examples/minimal_bed.json`：虚构手冲咖啡短片最小示例配置。
- `test_longform_edit.py`：离线单测（计划合法性、回执防篡改、缓存目录覆盖、踩点与闪避算法）。

## 环境依赖

- **多镜头拼装（`assemble` / `verify`）**：Python ≥ 3.11 + `ffmpeg` / `ffprobe`（macOS 推荐 `brew install ffmpeg-full`，也可用环境变量 `FFMPEG_BIN` 指定；无 `ffprobe` 时可回退到可选包 `av`）。
- **分轨踩点配乐（`mix` / `arrange_bed.py`）**：额外安装 `numpy` 与 `scipy`（`pip install numpy scipy`）。
- **缓存目录**：默认落在 `~/.cache/ai-video-studio-kit/long-cache`（7 天自动清理），可通过 `LONGFORM_CACHE_DIR` 环境变量改到其他目录。

## 最短使用步骤

### 1. 准备素材目录

把所有源镜头（`.mp4` / `.mov`）、48 kHz 立体声人声/干声和背景音乐 `.wav` 放在同一个项目文件夹里，参照 `examples/minimal_bed.json` 与 `examples/minimal_plan.json` 写好配置。

### 2. 分轨踩点配乐（可选，已有成轨可跳过）

```bash
python3 tools/longform-edit/long_edit.py mix path/to/minimal_bed.json path/to/minimal_plan.wav
```

运行后会生成 `minimal_plan.wav` 和 `minimal_plan.report.json`（记录每段音乐自动选中的最佳踩点偏移秒数）。

### 3. 本机多镜头拼装 + 完整性检查

```bash
python3 tools/longform-edit/long_edit.py assemble path/to/minimal_plan.json path/to/out-v1
```

默认要求与 `plan.json` 同名同目录的 `.wav`（或在 JSON 中用 `"audio": "mix.wav"` 指定）时长与总帧数一致（误差 `< 10ms`）。输出目录包含：

- `preview.mp4`：帧精准拼装后的预览成片；
- `receipt.json`：成片、计划、音轨和全部源素材的 SHA-256 指纹；
- `edit-check.json`：`edit_integrity.py` 的逐帧解码、音画边界偏差与防循环检查结果。

### 4. 接续花字调色与成片质检

拼好母版后，按需接入：

1. `tools/cn_douyin_kit/`：叠加花字、字幕、微锐化与人声去刺耳（`voice_deharsh.py`）；
2. `python3 tools/cn_douyin_kit/qc_gate.py --mp4 path/to/out-v1/preview.mp4 --spec path/to/qc_spec.json`：复核响度、黑帧、合规词、价格屏与 `edit_integrity`；
3. `skills/content-review/`：执行静音、闭眼、手机三遍审片并留存回执。
