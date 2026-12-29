"""插件注册表：产线名 → 插件类。新产线只需在 plugins/ 下加一个包并 @register。"""
from __future__ import annotations

import importlib
import pkgutil

_PIPELINES: dict[str, type] = {}
_loaded = False


def register(name: str):
    def deco(cls):
        cls.pipeline = name
        _PIPELINES[name] = cls
        return cls
    return deco


def load_plugins() -> None:
    global _loaded
    if _loaded:
        return
    import capeng.plugins as pkg
    for mod in pkgutil.iter_modules(pkg.__path__):
        importlib.import_module(f"capeng.plugins.{mod.name}")
    _loaded = True


def get(name: str) -> type:
    load_plugins()
    if name not in _PIPELINES:
        raise KeyError(f"没有产线 {name}；已注册：{', '.join(sorted(_PIPELINES))}")
    return _PIPELINES[name]


def names() -> list[str]:
    load_plugins()
    return sorted(_PIPELINES)


class Plugin:
    """所有产线插件的统一接口：拿到配置，在一次 Run 里干活，返回结果摘要。"""

    pipeline = ""

    def __init__(self, settings, platforms: dict, line: dict):
        self.settings = settings
        self.platforms = platforms
        self.line = line

    def run(self, run, **kwargs) -> dict:  # pragma: no cover - 接口
        raise NotImplementedError
