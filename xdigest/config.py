"""config.yaml + env vars into typed settings. Every validation error names the bad key."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, get_args, get_origin, get_type_hints
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from xdigest.errors import ConfigError

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_ENV_REF = re.compile(r"\$\{([A-Z0-9_]+)\}")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@dataclass
class Schedule:
    timezone: str
    runs: list[str]
    review_day: str


@dataclass
class DigestCfg:
    important_min_relevance: int
    medium_min_relevance: int
    low_min_relevance: int
    low_max: int
    important_max_sentences: int
    medium_max_sentences: int
    writer_batch_size: int


@dataclass
class DiscordCfg:
    silent_items: bool
    feedback_window_days: int


@dataclass
class Storage:
    prune_post_text_after_days: int


@dataclass
class FetchCfg:
    core_cap: int
    probation_cap: int
    run_post_cap: int
    first_fetch_lookback_hours: int
    quiet_accounts_once_a_day: bool


@dataclass
class BudgetGuard:
    """Degrade-level triggers from section 9, as ratios of the X API budget."""

    level1_projected_ratio: float
    level2_projected_ratio: float
    level3_projected_ratio: float
    level4_mtd_ratio: float
    level5_mtd_ratio: float
    level2_probation_cap: int
    level3_core_cap: int


@dataclass
class ScoreCfg:
    batch_size: int
    fewshot_each: int


@dataclass
class Rank:
    author_bonus: float
    repeat_window_days: int
    breaking_authors: int
    window_hours: int


@dataclass
class ThreadsCfg:
    max_threads: int
    max_posts_per_thread: int


@dataclass
class ListCfg:
    max_active: int
    probation_days: int
    bench_cooldown_days: int
    candidate_min_referrers: int
    bench_min_posts: int
    grok_move_cost_per_useful: float
    review_max_adds: int
    review_max_drops: int


@dataclass
class Budget:
    x: float
    xai: float
    llm: float

    @property
    def total(self) -> float:
        return self.x + self.xai + self.llm


@dataclass
class Prices:
    x_post_read: float
    x_user_read: float
    x_owned_read: float
    xai_x_search_call: float
    llm: dict  # model name -> {"input": USD per token, "output": USD per token}


@dataclass
class Models:
    scorer: str
    writer: str
    sweep: str


@dataclass
class LlmOptions:
    max_tokens: int
    scorer_effort: str
    writer_effort: str
    fallbacks_for: list[str]  # models that get server-side refusal fallbacks


@dataclass
class Settings:
    schedule: Schedule
    digest: DigestCfg
    discord: DiscordCfg
    storage: Storage
    fetch: FetchCfg
    score: ScoreCfg
    rank: Rank
    threads: ThreadsCfg
    list: ListCfg
    budget_usd: Budget
    budget_guard: BudgetGuard
    prices: Prices
    models: Models
    llm: LlmOptions

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.schedule.timezone)


def load_settings(path: str | Path | None = None) -> Settings:
    """Load and validate config.yaml. Raises ConfigError naming the first bad key."""
    path = Path(path or os.environ.get("XDIGEST_CONFIG") or "config.yaml")
    if not path.exists():
        raise ConfigError(
            str(path),
            "was not found",
            "run xdigest from the repository root, or set XDIGEST_CONFIG",
        )
    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as e:
        raise ConfigError(str(path), f"is not valid YAML ({e})") from e
    settings = _build(Settings, _interpolate(raw), "")
    _check_semantics(settings)
    return settings


def require_env(name: str) -> str:
    """Return a secret from the environment, or raise naming it and how to set it."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(
            name, "is not set", f"add {name} as a repository secret, or to .env for local runs"
        )
    return value


def load_dotenv(path: str | Path = ".env") -> None:
    """Read KEY=VALUE lines from .env into the environment. Real env vars win."""
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if value.strip():
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _interpolate(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_REF.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v) for v in value]
    return value


def _build(cls: type, data: Any, path: str) -> Any:
    where = path or "config.yaml"
    if not isinstance(data, dict):
        raise ConfigError(where, f"must be a mapping, got {type(data).__name__}")
    hints = get_type_hints(cls)
    names = [f.name for f in fields(cls)]
    for key in data:
        if key not in names:
            raise ConfigError(
                _join(path, key), "is not a known setting", "remove it from config.yaml"
            )
    values = {}
    for name in names:
        key = _join(path, name)
        if name not in data:
            raise ConfigError(key, "is missing", "add it to config.yaml (defaults in section 10)")
        values[name] = _coerce(hints[name], data[name], key)
    return cls(**values)


def _coerce(hint: Any, value: Any, key: str) -> Any:
    if isinstance(hint, type) and hasattr(hint, "__dataclass_fields__"):
        return _build(hint, value, key)
    origin = get_origin(hint)
    if hint is bool:
        if isinstance(value, bool):
            return value
        raise ConfigError(key, f"must be true or false, got {value!r}")
    if hint is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raise ConfigError(key, f"must be a whole number, got {value!r}")
    if hint is float:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
        raise ConfigError(key, f"must be a number, got {value!r}")
    if hint is str:
        if isinstance(value, str):
            return value
        raise ConfigError(key, f"must be text, got {value!r}")
    if hint is dict:
        if isinstance(value, dict):
            return value
        raise ConfigError(key, f"must be a mapping, got {value!r}")
    if origin is list:
        if not isinstance(value, list):
            raise ConfigError(key, f"must be a list, got {value!r}")
        (item_hint,) = get_args(hint)
        return [_coerce(item_hint, v, f"{key}[{i}]") for i, v in enumerate(value)]
    raise ConfigError(key, f"has an unsupported type {hint!r}")


def _check_semantics(s: Settings) -> None:
    try:
        ZoneInfo(s.schedule.timezone)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ConfigError(
            "schedule.timezone",
            f"is not a known time zone: {s.schedule.timezone!r}",
            "use an IANA name such as America/Los_Angeles",
        ) from e
    if not s.schedule.runs:
        raise ConfigError("schedule.runs", "must list at least one time")
    for i, t in enumerate(s.schedule.runs):
        if not _HHMM.match(t):
            raise ConfigError(f"schedule.runs[{i}]", f"must be HH:MM, got {t!r}")
    if s.schedule.review_day not in WEEKDAYS:
        raise ConfigError(
            "schedule.review_day", f"must be a weekday name, got {s.schedule.review_day!r}"
        )
    d = s.digest
    if not d.important_min_relevance > d.medium_min_relevance > d.low_min_relevance:
        raise ConfigError(
            "digest.important_min_relevance",
            "must be above medium_min_relevance, which must be above low_min_relevance",
        )


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key
