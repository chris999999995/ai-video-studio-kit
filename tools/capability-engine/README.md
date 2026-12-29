# 能力引擎（capeng）· 一页操作说明

内容生产 + 多账号管理的最小核心引擎。跟业务拍摄解耦：换业务线只改 `config/`，不改代码。
默认在本机运行。设置 `CE_VENV` 指向已装依赖的虚拟环境，运行 `bash bin/ce doctor` 检查。完整渲染需要 macOS、媒体工具和本地模型。集成脚本 tests/smoke.sh 需要独立测试账号环境及 SPORTS_VIDEO、FINANCE_VIDEO 两个素材路径。

远程模式仅用于自有设备。明确设置 CE_HOST 后运行 sync 会把引擎文件复制到远端 ~/.local/share/capeng/src/，同名文件会更新。另设 CE_FORCE_REMOTE=1 才会远程执行普通命令。请先检查同步目录中是否含私人配置。

成品和日志默认在执行机的 `~/Movies/内容工厂/`（不进 iCloud）。

时间轴示例默认使用相对路径 `input.mov`。请将自己的测试视频放在示例旁，或修改各镜头的 `src`。

## 验收标准

```bash
bash tests/smoke.sh
```


## 三个模块怎么用

| 模块 | 命令 | 检查内容 |
|---|---|---|
| A 数据图卡 | `bin/ce cards build --line sports --data samples/sports-20261202.yaml` | 图卡排版与导出 |
| B 视频装配 | `bin/ce video assemble --line sports --input <视频> --title "上行\|下行"` | 字幕、响度与画幅 |
| C 账号巡检 | `bin/ce patrol run --due` → 看截图 → `bin/ce patrol mark <账号> 正常可见\|限流异常\|封禁` | 账号状态与确认记录 |

公共参数：`--note "备注"`、`--tag 标签`（可多个）、`--json`。

其他命令：
- `bin/ce doctor`：检查环境
- `bin/ce accounts list|validate`：账号列表或配置校验
- `bin/ce runs [ls|show <run_id>]`：运行记录
- `bin/ce byproducts export --tag <标签> --to <目录>`：按标签导出实操素材

## 每个模块做了什么

- **A**：读取数据文件，套业务线配色模板，用无头 Chrome 渲染出图，再按平台分配页面（例如 X 只配数据反差卡），最后打成成品包。
- **B**：本地转写（mlx-whisper），生成逐词高亮字幕，响度统一到 -14 LUFS（两遍 loudnorm）。画幅自动选：比例接近就裁满，差得多就加模糊底。字幕避开平台上下的安全边距，一条命令出全部规格并归档。
  - 转写有错字时，把对照写进业务线配置的 `subtitle.corrections`，例如 `{扎金: 滞纳金}`。
  - 不要设 `asr_prompt`：实测提示词会被原样吐进字幕。
- **C**：从 `config/accounts.yaml` 读账号，按到期规则巡检（首帖后 24h、48h 各一次，之后每 7 天）。每个链接用全新的临时空 profile 打开，读页面 + 截图，用完立刻关浏览器并删目录。
  - 初判有 5 种：初判:正常可见 / 初判:疑似不可见 / 遇拦截/需人工核验 / 检查失败/需人工核验 / 无法判定/需人工核验。
  - 只有人工 `mark` 才算巡过；三个结论与 Base 单选同名。
  - 护栏：不碰现有 Chrome 登录态，不改 UA，不绕过验证。登录墙或验证页一律判「遇拦截」。

## 产出放哪（执行机 `~/Movies/内容工厂/`）

```
products/CNT-<线>-<日期>-<序号>/manifest.json + variants/   ← 成品包（内容→矩阵的唯一交接物）
runs/<run_id>/run.json                                      ← 每次运行：步骤耗时、工具版本、备注/标签、报错
runlog.jsonl  byproducts/index.jsonl                         ← 运行总账、副产品索引（转写稿、字幕、截图、HTML）
patrol/log.jsonl  patrol/screens/<日期>/                     ← 巡检日志、截图、页面文字
```

## 加一条业务线 / 加一个号

- 业务线：在 `config/lines/` 复制一份 yaml，改 `code`、配色、目标平台。可以用 `extends: sports` 只写差异（见 `demo.yaml`）。
- 平台规格、巡检判读特征：`config/platforms.yaml`。
- 账号：按 `config/accounts.yaml` 顶部字段说明加一条，然后 `bin/ce accounts validate`。不写手机号、密码、验证码。

## 代码结构

```
capeng/core/      配置级联、插件注册、任务编号、运行记录、成品包      ← 内核，不含业务
capeng/adapters/  chrome / ffmpeg / asr(mlx_whisper)                 ← 换工具只换这层
                  feishu_base / publish / whisperx                    ← 预留接口，未实现
capeng/plugins/   cards / video / matrix                              ← 三条管线
config/ templates/ samples/ tests/
```

## 已知限制

- TikTok 在无头浏览器里作品列表常加载失败，初判会是「无法判定/需人工核验」，看截图确认即可。
- 测试用的两段视频都是已出片的成品，画面里有原字幕，叠加属正常。真实使用时喂原始素材。
- 飞书 Base 回写、自动发布、WhisperX 精对齐都只留了接口，今天没做。

## D · L2 装配

```bash
bin/ce doctor
bin/ce l2 build --timeline samples/l2-truck-yard.json
bin/ce l2 build --timeline samples/l2-truck-yard.json --locale fr
```

命令默认出英文，`--locale` 可选 `en`、`fr`、`es`。已有顶层 `vo` 的单语时间轴直接构建。可用 `--output 路径.mp4` 同时导出一份独立 MP4。启用远程模式时，时间轴素材需能由执行机器读到。

| 时间轴字段 | 用法 |
|---|---|
| `project` | 指定 `width`、`height`、`fps`，可用 `duration` 校验镜头总时长。 |
| `shots` | 按成片顺序列出镜头 `id`、素材 `src`、入出点 `in` / `out`（秒）。支持绝对路径、`~/` 和相对时间轴的路径。用 `fit: "blur-fit"` 完整保留横向画面，或用 `crop` 铺满裁切。 |
| `vo` | 每句指定 `id`、`shot`、镜头内 `start`（秒）、`text`。可另填字幕 `caption` 和语速 `speed`。有多语配置时可使用配置中的默认音色，单语时间轴应填 Kokoro 的 `lang`、`voice`。 |
| `layers` | `fob` 模板用 `data.quote`，`cta` 用 `data.label`。在 `placements` 里指定 `shot` 和镜头内起止时间。 |
| `vars` | 字符串变量。修改 `vars.fob`（如 `USD 8,700–9,600`）同时更新引用 `{fob}` 的报价图层、口播和字幕。 |
| `locales` | 将各语种的 `vo` 放在各自语言下。换语言时传对应的 `--locale`，镜头和图层可以共用。 |
| 原声保护（`shots[].protected`） | 设为 `true` 即保护整镜。素材须有音轨，配音和背景音乐在这段为数字零。 |

L2 配置集中在 `config/engine.yaml` 的 `l2` 段，响度用同文件的全局 `loudness`。需在执行机器的 capeng venv 安装 `pyproject.toml` 的 `l2` 依赖组，将 Kokoro 权重和音色存入 `l2.model`，把两份 npm 清单复制到 `l2.hyperframes_runtime` 后运行 `npm ci --ignore-scripts`。HyperFrames 配置和临时浏览器数据放在 `l2.hyperframes_config`，禁用遥测和自动更新。可用 `ce doctor` 检查权重、HyperFrames、Chrome 及法西音素加载。

默认 MP4 位于 `~/Movies/内容工厂/products/CNT-L2-*/variants/`，同包有 `manifest.json`。时间轴快照、整片 SRT、配音及音乐分轨、制品命中记录在 `runs/<run_id>/`，总账为 `runlog.jsonl`。时间轴未指定发布平台时，成品包的平台映射留空。原样热跑复用全部制品，整片混音和封装仍会执行。
