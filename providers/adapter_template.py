#!/usr/bin/env python3
"""
视频生成统一适配器模板（Provider Adapter Template）
复制本文件为 providers/my_provider.py，并按你自己的视频生成 API 补齐三个方法即可。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class VideoJobRequest:
    prompt: str
    duration_s: int = 10
    aspect_ratio: str = "9:16"
    model: str = ""
    reference_image: Optional[str] = None
    reference_audio: Optional[str] = None


class BaseVideoProvider:
    def __init__(self) -> None:
        self.base_url = os.environ.get("VIDEO_API_BASE_URL", "").rstrip("/")
        self.api_key = os.environ.get("VIDEO_API_KEY", "")
        self.default_model = os.environ.get("VIDEO_DEFAULT_MODEL", "")

    def estimate_cost(self, req: VideoJobRequest) -> str:
        """返回可读的估价说明，供提交前人工确认。"""
        return f"model={req.model or self.default_model}, duration={req.duration_s}s, ratio={req.aspect_ratio}"

    def submit_job(self, req: VideoJobRequest) -> str:
        """向你的 API 提交异步生成任务，返回 task_id。"""
        raise NotImplementedError("请按你的视频平台接口文档实现 submit_job()")

    def poll_and_download(self, task_id: str, output_path: Path) -> Path:
        """轮询任务状态并下载成品到 output_path。"""
        raise NotImplementedError("请按你的视频平台接口文档实现 poll_and_download()")
