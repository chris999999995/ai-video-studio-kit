"""配置加载：默认 ← 平台规格 ← 业务线配置 ← 任务文件 ← 命令行参数。

引擎代码不认识任何具体业务；业务差异全部来自 config/lines/<业务线>.yaml。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ENGINE_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ENGINE_ROOT / "config"
TEMPLATE_DIR = ENGINE_ROOT / "templates"


class ConfigError(Exception):
    """配置缺失或写错。报给人看，不打堆栈。"""


def load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def dig(d: dict, dotted: str, default: Any = None) -> Any:
    cur: Any = d
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


@dataclass
class Settings:
    raw: dict
    output_root: Path

    def get(self, dotted: str, default: Any = None) -> Any:
        return dig(self.raw, dotted, default)


def load_settings() -> Settings:
    raw = load_yaml(CONFIG_DIR / "engine.yaml")
    out = os.environ.get("CE_OUTPUT_ROOT") or raw.get("output_root") or "~/Movies/内容工厂"
    root = Path(os.path.expanduser(out))
    root.mkdir(parents=True, exist_ok=True)
    return Settings(raw=raw, output_root=root)


def load_platforms() -> dict:
    return load_yaml(CONFIG_DIR / "platforms.yaml")


def list_lines() -> list[str]:
    return sorted(p.stem for p in (CONFIG_DIR / "lines").glob("*.yaml"))


def load_line(name: str, _chain: tuple = ()) -> dict:
    if name in _chain:
        raise ConfigError(f"业务线配置循环继承：{' → '.join(_chain + (name,))}")
    path = CONFIG_DIR / "lines" / f"{name}.yaml"
    if not path.exists():
        raise ConfigError(f"找不到业务线配置 config/lines/{name}.yaml；现有：{', '.join(list_lines())}")
    cfg = load_yaml(path)
    parent = cfg.pop("extends", None)
    if parent:
        cfg = deep_merge(load_line(parent, _chain + (name,)), cfg)
    cfg["key"] = name
    if not cfg.get("code"):
        raise ConfigError(f"config/lines/{name}.yaml 缺少 code（成品编号前缀）")
    return cfg


def resolve_input(p: str | os.PathLike) -> Path:
    """命令行给的路径：先按当前目录找，找不到再按引擎根目录找（方便 samples/ 相对路径）。"""
    path = Path(os.path.expanduser(str(p)))
    if path.is_absolute():
        return path
    for base in (Path.cwd(), ENGINE_ROOT):
        cand = base / path
        if cand.exists():
            return cand.resolve()
    return (Path.cwd() / path).resolve()
