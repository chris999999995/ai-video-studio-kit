# 自带视频生成 API 接入指南（给 FDE / 工程师 & Agent）

本仓库刻意**不绑定任何私有中转站**。如果你想让本地 Agent 直接调用你自己的视频生成接口，按以下三步接入：

1. 复制 `.env.example` 为 `.env`，自己填入 `VIDEO_API_BASE_URL` 和 `VIDEO_API_KEY`（`.env` 已被 `.gitignore` 忽略）。
2. 把你所用平台（通义万相、可灵、Runway、Seedance、fal.ai、Replicate 或自建聚合站）的接口文档或一条不含密钥的 `curl` 示例贴给 Agent。
3. 让 Agent 参照 `adapter_template.py` 在本目录生成 `my_provider.py`，实现三个统一方法：`estimate_cost`、`submit_job`、`poll_and_download`。

> 安全约定：任何出片调用前，Agent 必须先输出估价与参数，等人工确认后再执行提交。
