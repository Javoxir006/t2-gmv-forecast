"""Credentiallar repoda yo'qligini tekshirish (qiymatlar hech qachon chop etilmaydi)."""
import subprocess
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def _git(*args) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, encoding="utf-8", errors="replace")


def test_env_not_tracked_and_ignored():
    tracked = _git("ls-files").splitlines()
    assert ".env" not in tracked
    assert not any(Path(t).name.startswith(".env") and t != ".env.example" for t in tracked)
    assert ".env" in _git("check-ignore", ".env")


def test_env_example_has_empty_values():
    vals = dotenv_values(ROOT / ".env.example")
    assert vals, ".env.example bo'sh bo'lmasligi kerak (kalitlar ro'yxati)"
    assert all(not v for v in vals.values())


def test_password_not_in_repo_or_history():
    env = ROOT / ".env"
    if not env.exists():
        return
    vals = dotenv_values(env)
    secrets = [v for k, v in vals.items() if v and "PASS" in k.upper() and len(v) >= 6]
    if not secrets:
        return
    history = _git("log", "--all", "-p", "--no-color")
    tracked_text = "".join((ROOT / f).read_text(encoding="utf-8", errors="replace")
                           for f in _git("ls-files").splitlines() if (ROOT / f).is_file())
    for s in secrets:
        assert s not in tracked_text, "parol kuzatilayotgan faylda topildi"
        assert s not in history, "parol git tarixida topildi"


def test_connection_string_not_hardcoded():
    for f in _git("ls-files").splitlines():
        if f.endswith((".py", ".sql", ".yaml", ".md")):
            t = (ROOT / f).read_text(encoding="utf-8", errors="replace")
            assert "postgresql://" not in t or "USER:PASSWORD" in t, f
