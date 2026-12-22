"""Runtime paths and API contact settings follow the environment."""

from mneme.core.http import user_agent
from mneme.core.paths import data_dir


def test_data_dir_uses_environment_override(monkeypatch, tmp_path):
    monkeypatch.setenv("MNEME_DATA_DIR", str(tmp_path / "store"))
    assert data_dir() == tmp_path / "store"


def test_data_dir_defaults_to_working_directory(monkeypatch, tmp_path):
    monkeypatch.delenv("MNEME_DATA_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert data_dir() == tmp_path / "data"


def test_user_agent_includes_operator_contact(monkeypatch):
    monkeypatch.delenv("MNEME_CONTACT", raising=False)
    assert user_agent() == "MNEME/1.0"
    monkeypatch.setenv("MNEME_CONTACT", "maintainers@example.org")
    assert user_agent() == "MNEME/1.0 (maintainers@example.org)"
