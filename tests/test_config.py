import pytest

from finance_tracker.config import load_settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("MONO_TOKEN", "DATA_DIR", "CATEGORY_RULES"):
        monkeypatch.delenv(name, raising=False)


def test_defaults_without_env_file(tmp_path):
    settings = load_settings(tmp_path)
    assert settings.mono_token == ""
    assert settings.db_path == tmp_path / "data" / "finance.sqlite3"
    assert settings.rules_path is None


def test_env_file_saved_by_notepad(tmp_path):
    (tmp_path / ".env").write_text(
        '# comment\nMONO_TOKEN = "abc"\nDATA_DIR=./private\n', encoding="utf-8-sig", newline="\r\n"
    )
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "category_rules.toml").touch()
    settings = load_settings(tmp_path)
    assert settings.mono_token == "abc"
    assert settings.data_dir == tmp_path / "private"
    assert settings.rules_path == tmp_path / "private" / "category_rules.toml"


def test_environment_overrides_env_file(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("MONO_TOKEN=from-file\n", encoding="utf-8")
    monkeypatch.setenv("MONO_TOKEN", "from-environment")
    assert load_settings(tmp_path).mono_token == "from-environment"


def test_configured_rules_path_is_kept_even_if_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("CATEGORY_RULES", "missing.toml")
    assert load_settings(tmp_path).rules_path == tmp_path / "missing.toml"
