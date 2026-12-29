"""运行日志 + 副产品捕获。

每次运行：runs/<run_id>/run.json（全量）+ runlog.jsonl（一行摘要）。
中间产物（渲染页、转写稿、字幕、截图）登记进 byproducts/index.jsonl，带可选 note / tags，
以后按标签一键导出实操素材。
"""
from __future__ import annotations

import platform
import secrets
import socket
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

from capeng import __version__
from capeng.core.util import append_jsonl, now, now_iso, write_json


class Run:
    def __init__(self, settings, pipeline: str, line: str | None, note: str | None = None,
                 tags: list[str] | None = None, args: dict | None = None):
        self.settings = settings
        self.pipeline = pipeline
        self.line = line
        self.note = note
        self.tags = list(tags or [])
        self.args = args or {}
        self.run_id = f"{now():%Y%m%d-%H%M%S}-{pipeline.replace('.', '-')}-{secrets.token_hex(2)}"
        self.dir = settings.output_root / "runs" / self.run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.started_at = now_iso()
        self._t0 = perf_counter()
        self.steps: list[dict] = []
        self.artifacts: list[dict] = []
        self.products: list[dict] = []
        self.tools: dict[str, str] = {}
        self.seconds = 0.0

    @contextmanager
    def step(self, name: str, **meta):
        rec = {"name": name, "status": "running", **meta}
        self.steps.append(rec)
        t0 = perf_counter()
        try:
            yield rec
            rec["status"] = "ok"
        except BaseException as e:
            rec["status"] = "failed"
            rec["error"] = f"{type(e).__name__}: {e}"
            raise
        finally:
            rec["seconds"] = round(perf_counter() - t0, 3)

    def tool(self, name: str, version: str) -> None:
        self.tools[name] = version

    def byproduct(self, path: Path, kind: str, job_id: str | None = None,
                  note: str | None = None, tags: list[str] | None = None) -> None:
        path = Path(path)
        self.artifacts.append({
            "path": str(path), "kind": kind, "job_id": job_id,
            "bytes": path.stat().st_size if path.exists() else None,
            "note": note if note is not None else self.note,
            "tags": list(tags) if tags is not None else list(self.tags),
        })

    def add_product(self, job_id: str, product_dir: Path) -> None:
        self.products.append({"job_id": job_id, "path": str(product_dir)})

    def summary(self, status: str) -> dict:
        return {
            "run_id": self.run_id, "pipeline": self.pipeline, "line": self.line,
            "status": status, "started_at": self.started_at, "seconds": self.seconds,
            "products": [p["job_id"] for p in self.products],
            "note": self.note, "tags": self.tags,
        }

    def finish(self, status: str, error: str | None = None, trace: str | None = None) -> None:
        self.seconds = round(perf_counter() - self._t0, 3)
        record = {
            **self.summary(status),
            "finished_at": now_iso(),
            "host": socket.gethostname(),
            "engine_version": __version__,
            "python": platform.python_version(),
            "args": self.args,
            "tools": self.tools,
            "steps": self.steps,
            "products": self.products,
            "artifacts": self.artifacts,
            "error": error,
            "trace": trace,
        }
        write_json(self.dir / "run.json", record)
        root = self.settings.output_root
        append_jsonl(root / "runlog.jsonl", {**self.summary(status), "error": error})
        for a in self.artifacts:
            append_jsonl(root / "byproducts" / "index.jsonl", {
                "ts": record["finished_at"], "run_id": self.run_id, "pipeline": self.pipeline,
                "line": self.line, **a,
            })
