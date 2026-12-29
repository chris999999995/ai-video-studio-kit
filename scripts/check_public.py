"""Check public documentation and common accidental inclusions without printing matches."""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

ET.parse("docs/cover.svg")
ET.parse("docs/architecture.svg")
blocked = re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[\w]{40,}|sk-[A-Za-z0-9_-]{30,}")
errors = []
readme = Path("README.md").read_text(encoding="utf-8")
for heading in ("## 非技术用户", "## 技术用户"):
    if heading not in readme.splitlines():
        errors.append(f"Missing README section: {heading}")

for path in Path(".").rglob("*"):
    if set(path.parts) & {".git", ".venv", "venv", "__pycache__", "node_modules", "my-feedback"}:
        continue
    if path.is_symlink() or not path.is_file():
        continue
    if path.suffix == ".md":
        for link in re.findall(r"\]\(([^ )]+)\)", path.read_text(encoding="utf-8")):
            if ":" not in link and not (path.parent / link.split("#")[0]).exists():
                errors.append(f"Missing local link in {path}")
    if path.suffix in {".md", ".py", ".sh", ".json", ".toml", ".yml", ".yaml", ".html", ".example", ".svg", ".command", ".jsonl", ""}:
        if blocked.search(path.read_bytes()):
            errors.append(f"Review credential pattern in {path}")
if errors:
    raise SystemExit("\n".join(errors))
print("Documentation and common credential patterns checked")
