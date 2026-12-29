"""Content-addressed artifacts, with per-key locking and atomic publication."""
from __future__ import annotations

import fcntl
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


class Cache:
    def __init__(self, root: Path, namespace: str, rows: list[dict]):
        self.root = root
        self.namespace = namespace
        self.rows = rows

    def get(self, kind: str, ident: str, inputs, suffix: str, build) -> dict:
        start = monotonic()
        payload = json.dumps([self.namespace, kind, inputs], sort_keys=True, ensure_ascii=False)
        key = hashlib.sha256(payload.encode()).hexdigest()
        directory = self.root / kind
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (key + suffix)
        with path.with_suffix(".lock").open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            receipt = path.with_suffix(".sha256")
            checksum = digest(path) if path.is_file() and path.stat().st_size else None
            hit = bool(checksum and receipt.is_file() and receipt.read_bytes() == checksum.encode())
            if not hit:
                with TemporaryDirectory(dir=directory, prefix=".build-") as stage:
                    temp = Path(stage) / ("artifact" + suffix)
                    build(temp)
                    if not temp.is_file() or not temp.stat().st_size:
                        raise ValueError(f"{kind}/{ident} 没有产生有效制品")
                    checksum = digest(temp)
                    temp.replace(path)
                    receipt.write_bytes(checksum.encode())
        row = {"kind": kind, "id": ident, "status": "hit" if hit else "rebuilt",
               "key": key, "sha256": checksum, "path": str(path),
               "seconds": round(monotonic() - start, 3)}
        self.rows.append(row)
        return row
