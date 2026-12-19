import pytest
import yaml

from xdigest.config import load_settings, require_env
from xdigest.db import REPO_ROOT
from xdigest.errors import ConfigError


def _write(tmp_path, mutate):
    data = yaml.safe_load((REPO_ROOT / "config.yaml").read_text())
    mutate(data)
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def test_shipped_config_loads():
    s = load_settings(REPO_ROOT / "config.yaml")
    assert s.digest.low_max == 15
    assert s.budget_usd.total == 46
    assert s.schedule.timezone == "America/Los_Angeles"


@pytest.mark.parametrize(
    ("mutate", "key"),
    [
        (lambda d: d["digest"].update(low_max="lots"), "digest.low_max"),
        (lambda d: d["fetch"].pop("core_cap"), "fetch.core_cap"),
        (lambda d: d["rank"].update(surprise=1), "rank.surprise"),
        (lambda d: d["schedule"].update(timezone="Mars/Olympus"), "schedule.timezone"),
        (lambda d: d["schedule"].update(runs=["7am"]), "schedule.runs[0]"),
        (lambda d: d["discord"].update(silent_items="yes"), "discord.silent_items"),
        (lambda d: d["digest"].update(medium_min_relevance=9), "digest.important_min_relevance"),
    ],
)
def test_errors_name_the_bad_key(tmp_path, mutate, key):
    with pytest.raises(ConfigError) as e:
        load_settings(_write(tmp_path, mutate))
    assert e.value.key == key
    assert key in str(e.value) and "Fix:" in str(e.value)


def test_models_come_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SCORER_MODEL", "small-model")
    s = load_settings(REPO_ROOT / "config.yaml")
    assert s.models.scorer == "small-model"
    assert s.models.writer == ""


def test_missing_config_file_says_where_to_run(tmp_path):
    with pytest.raises(ConfigError, match="repository root"):
        load_settings(tmp_path / "nope.yaml")


def test_require_env_names_the_secret():
    with pytest.raises(ConfigError, match="X_BEARER_TOKEN is not set"):
        require_env("X_BEARER_TOKEN")
