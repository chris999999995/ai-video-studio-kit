"""成品包：内容引擎唯一的对外契约。矩阵引擎只认成品包。

products/<成品编号>/
  manifest.json   编号、业务线、来源与授权、是否 AI、各平台版本、校验结果、发布回执（预留）、数据（预留）
  variants/       各平台版本文件
"""
from __future__ import annotations

import shutil
from pathlib import Path

from capeng import __version__
from capeng.core.util import now_iso, write_json


def write_product(settings, run, job, variants: list[dict], checks: dict | None = None,
                  extra: dict | None = None) -> Path:
    """variants: [{"file": Path, "name": str, "platforms": [..], "spec": {...}, "meta": {...}}]
    文件从运行目录移进成品包（不复制，省空间）。同编号重跑会整体替换旧版本。"""
    pdir = settings.output_root / "products" / job.job_id
    vdir = pdir / "variants"
    if vdir.exists():
        shutil.rmtree(vdir)
    vdir.mkdir(parents=True)
    out, platform_map = [], {}
    for v in variants:
        dst = vdir / v["name"]
        shutil.move(str(v["file"]), dst)
        rel = str(dst.relative_to(pdir))
        out.append({"path": rel, "bytes": dst.stat().st_size, "platforms": v.get("platforms", []),
                    "spec": v.get("spec", {}), **v.get("meta", {})})
        for p in v.get("platforms", []):
            platform_map.setdefault(p, []).append(rel)
    params = job.params or {}
    manifest = {
        "job_id": job.job_id,
        "line": job.line,
        "pipeline": job.pipeline,
        "run_id": run.run_id,
        "created_at": now_iso(),
        "engine_version": __version__,
        "inputs": job.inputs,
        "targets": job.targets,
        "variants": out,
        "platform_map": platform_map,
        "provenance": {
            "rights": params.get("rights", "待填"),
            "ai_generated": params.get("ai_generated", "待填"),
            "disclosure": params.get("disclosure", "待填"),
        },
        "cost": {"cash_usd": 0, "note": "本地引擎，无按条费用"},
        "checks": checks or {},
        "publish": {"status": "未发布", "posts": []},
        "metrics": {},
        "note": job.note,
        "tags": job.tags,
        **(extra or {}),
    }
    write_json(pdir / "manifest.json", manifest)
    run.add_product(job.job_id, pdir)
    return pdir
