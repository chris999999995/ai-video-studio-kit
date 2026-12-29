from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

TZ = timezone(timedelta(hours=8))


def now() -> datetime:
    return datetime.now(TZ)


def now_iso() -> str:
    return now().isoformat(timespec="seconds")


def parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    dt = datetime.fromisoformat(str(s))
    return dt if dt.tzinfo else dt.replace(tzinfo=TZ)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, path)


def append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


class CmdError(RuntimeError):
    pass


def sh(cmd: list[str], cwd: Path | None = None, timeout: float | None = None,
       check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """跑外部命令；超时就整组杀掉（Chrome 会派生子进程）。"""
    proc = subprocess.Popen([str(c) for c in cmd], cwd=cwd, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:          # macOS 上进程组可能已散或不许整组发信号，退回只杀主进程
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:   # 孤儿子进程还占着管道，不再等
            for f in (proc.stdout, proc.stderr):
                if f:
                    f.close()
        raise CmdError(f"超时 {timeout}s：{Path(str(cmd[0])).name}")
    cp = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    if check and proc.returncode != 0:
        tail = "\n".join((err or out or "").strip().splitlines()[-12:])
        raise CmdError(f"{Path(str(cmd[0])).name} 退出码 {proc.returncode}\n{tail}")
    return cp


def hex_to_ass(color: str, alpha: int = 0) -> str:
    """#RRGGBB → ASS 的 &HAABBGGRR。"""
    c = color.lstrip("#")
    r, g, b = c[0:2], c[2:4], c[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()
