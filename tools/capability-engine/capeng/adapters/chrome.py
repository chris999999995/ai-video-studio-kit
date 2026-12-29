"""Chrome 无头适配器。

护栏（巡检用户约定）：
- 每次都用 tempfile 新建的空 profile，用完整组杀进程、删目录；
- 绝不读取、引用或拷贝 ~/Library/Application Support/Google/Chrome 等现有登录态目录；
- 不改 User-Agent、不注入脚本、不尝试绕过任何验证。
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from capeng.core.util import CmdError, sh

DEFAULT_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
_FORBIDDEN = ("Library/Application Support/Google", "Library/Application Support/Chromium")


def chrome_bin(settings) -> str:
    path = settings.get("chrome_bin") or DEFAULT_BIN
    if not Path(path).exists():
        raise CmdError(f"找不到 Chrome：{path}")
    return path


def version(settings) -> str:
    return sh([chrome_bin(settings), "--version"], timeout=20).stdout.strip()


@contextmanager
def temp_profile():
    d = tempfile.mkdtemp(prefix="ce-chrome-")
    if any(x in d for x in _FORBIDDEN) or any(Path(d).iterdir()):
        raise RuntimeError("临时 profile 不是全新空目录，拒绝运行")
    try:
        yield d
    finally:
        # 按这个临时目录的唯一路径收尾：凡是还用着它的 Chrome 进程一律结束，再删目录
        subprocess.run(["pkill", "-9", "-f", f"--user-data-dir={d}"], capture_output=True)
        shutil.rmtree(d, ignore_errors=True)


def _args(settings, profile: str, w: int, h: int) -> list[str]:
    return [
        chrome_bin(settings), "--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--no-first-run", "--no-default-browser-check", "--disable-extensions",
        "--disable-sync", "--mute-audio", f"--user-data-dir={profile}",
        f"--window-size={w},{h}", "--force-device-scale-factor=1",
    ]


def _page_args(args: list[str], budget_ms: int | None, lang: str | None, load_ms: int | None) -> list[str]:
    if budget_ms:
        args.append(f"--virtual-time-budget={budget_ms}")
    if load_ms:                      # Chrome 自带的加载上限：到点停止加载并出结果，防止视频站一直不空闲
        args.append(f"--timeout={load_ms}")
    if lang:
        args.append(f"--lang={lang}")
    return args


def screenshot(settings, url: str, out: Path, w: int, h: int, profile: str,
               timeout: float = 60, budget_ms: int | None = None, lang: str | None = None,
               load_ms: int | None = None) -> Path:
    args = _page_args(_args(settings, profile, w, h), budget_ms, lang, load_ms)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sh(args + [f"--screenshot={out}", url], timeout=timeout)
    if not out.exists():
        raise CmdError(f"Chrome 没有产出截图：{out.name}")
    return out


def dump_dom(settings, url: str, w: int, h: int, profile: str, timeout: float = 40,
             budget_ms: int | None = 8000, lang: str | None = None, load_ms: int | None = None) -> str:
    args = _page_args(_args(settings, profile, w, h), budget_ms, lang, load_ms)
    return sh(args + ["--dump-dom", url], timeout=timeout).stdout
