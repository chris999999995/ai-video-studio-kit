"""统一账号配置模型。来源今天是 config/accounts.yaml；飞书 Base 是预留适配器（adapters/feishu_base.py）。"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from capeng.core.config import CONFIG_DIR, load_yaml
from capeng.core.util import parse_time

REQUIRED = ("id", "line", "platform", "handle", "profile_url")


@dataclass
class Account:
    id: str
    line: str
    platform: str
    handle: str
    profile_url: str
    check_urls: list[str] = field(default_factory=list)
    first_post_at: str | None = None
    owner: str | None = None
    device: str | None = None
    status: str | None = None
    note: str | None = None

    @property
    def urls(self) -> list[str]:
        return [self.profile_url, *(self.check_urls or [])]

    def to_dict(self) -> dict:
        return asdict(self)


def accounts_path() -> Path:
    return Path(os.environ.get("CE_ACCOUNTS") or CONFIG_DIR / "accounts.yaml")


def load_raw() -> list[dict]:
    return load_yaml(accounts_path()).get("accounts") or []


def validate(raw: list[dict], platforms_cfg: dict) -> list[str]:
    known = set((platforms_cfg.get("account_platforms") or {}).keys()) - {"common"}
    errs, seen = [], set()
    for i, a in enumerate(raw, 1):
        where = f"第 {i} 条（{a.get('id', '无编号')}）"
        for k in REQUIRED:
            if not a.get(k):
                errs.append(f"{where} 缺少 {k}")
        if a.get("id") in seen:
            errs.append(f"{where} 编号重复")
        seen.add(a.get("id"))
        if a.get("platform") and a["platform"] not in known:
            errs.append(f"{where} 平台 {a['platform']} 未登记，可选：{', '.join(sorted(known))}")
        for u in [a.get("profile_url"), *(a.get("check_urls") or [])]:
            if u and not str(u).startswith("https://"):
                errs.append(f"{where} 链接必须以 https:// 开头：{u}")
        try:
            parse_time(a.get("first_post_at"))
        except ValueError:
            errs.append(f"{where} first_post_at 不是合法时间：{a.get('first_post_at')}")
    return errs


def load_accounts(platforms_cfg: dict) -> tuple[list[Account], list[str]]:
    raw = load_raw()
    errs = validate(raw, platforms_cfg)
    accs = [] if errs else [Account(**{k: v for k, v in a.items() if k in Account.__dataclass_fields__})
                            for a in raw]
    return accs, errs
