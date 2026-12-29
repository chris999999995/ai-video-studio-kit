"""运行器：加载配置 → 找插件 → 开一次 Run → 执行 → 落日志（失败也落，现场留在 runs/<run_id>/）。"""
from __future__ import annotations

import traceback

from capeng.core import registry
from capeng.core.config import load_line, load_platforms, load_settings
from capeng.core.runlog import Run


def execute(pipeline: str, line_name: str | None, kwargs: dict,
            note: str | None = None, tags: list[str] | None = None) -> dict:
    settings = load_settings()
    platforms = load_platforms()
    line = load_line(line_name) if line_name else {}
    cls = registry.get(pipeline)
    run = Run(settings, pipeline, line_name, note=note, tags=tags,
              args={k: str(v) for k, v in kwargs.items()})
    plugin = cls(settings, platforms, line)
    try:
        result = plugin.run(run, **kwargs) or {}
    except BaseException as e:
        run.finish("failed", error=f"{type(e).__name__}: {e}", trace=traceback.format_exc())
        raise
    run.finish("ok")
    result.update(run_id=run.run_id, run_dir=str(run.dir), seconds=run.seconds,
                  steps=[{k: s.get(k) for k in ("name", "status", "seconds")} for s in run.steps])
    return result
