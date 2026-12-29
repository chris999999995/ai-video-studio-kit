"""任务模型：一个成品编号 = 一个 Job = 一个成品包。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Job:
    job_id: str
    line: str
    pipeline: str
    inputs: dict
    targets: list[str]
    params: dict = field(default_factory=dict)
    note: str | None = None
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def make_job_id(products_dir: Path, code: str, date_str: str, hint: str | None = None) -> str:
    """成品编号：CNT-<业务线代码>-<YYYYMMDD>-<序号或数据里给的 id>。"""
    prefix = f"CNT-{code}-{date_str}"
    if hint:
        return f"{prefix}-{hint}"
    nums = []
    if products_dir.exists():
        for p in products_dir.glob(prefix + "-*"):
            tail = p.name.rsplit("-", 1)[-1]
            if tail.isdigit():
                nums.append(int(tail))
    return f"{prefix}-{max(nums, default=0) + 1:02d}"
