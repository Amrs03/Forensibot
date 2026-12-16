"""Secret scan and shipping hygiene: runs over every tracked or shippable file."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEY = re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}")
SKIP_DIRS = {".venv", ".git", "out", "__pycache__", ".pytest_cache", "node_modules"}


def shippable():
    for p in ROOT.rglob("*"):
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS) and p.suffix not in (".png", ".mp4", ".pdf", ".docx", ".zip"):
            yield p


def test_no_api_key_in_any_file():
    hits = [str(p) for p in shippable() if p.name != ".env" and KEY.search(p.read_text(errors="ignore"))]
    assert not hits, hits


def test_env_example_is_empty_and_env_is_ignored():
    ex = (ROOT / ".env.example").read_text()
    assert re.search(r"^ANTHROPIC_API_KEY=\s*$", ex, re.M)
    assert ".env" in (ROOT / ".gitignore").read_text().split()


def test_shipped_package_never_imports_the_fake_model():
    for p in (ROOT / "forensibot").rglob("*.py"):
        text = p.read_text()
        assert "fake_model" not in text and "FakeModel" not in text, p


def test_scorer_is_not_a_lookup():
    src = (ROOT / "forensibot" / "imaging.py").read_text()
    assert "yaml" not in src.lower() and "scripted" not in src.lower().replace("not scripted", "")
