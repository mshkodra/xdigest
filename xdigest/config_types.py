"""Typed settings: one dataclass per `config.yaml` section. Loaded by `config.py`."""

from __future__ import annotations

from dataclasses import dataclass
from zoneinfo import ZoneInfo


@dataclass
class Schedule:
    timezone: str
    runs: list[str]
    review_day: str
    catch_up_hours: int


@dataclass
class DigestCfg:
    important_min_relevance: int
    medium_min_relevance: int
    low_min_relevance: int
    low_max: int
    important_max_sentences: int
    medium_max_sentences: int
    writer_batch_size: int
    quote_chars: int
    important_reactions: int
    medium_reactions: int


@dataclass
class DiscordCfg:
    silent_items: bool
    feedback_window_days: int
    reaction_pause_seconds: float
    history_pages: int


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
    max_context_posts: int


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
    xai_post_fetched: float
    xai_user_fetched: float
    llm: dict  # model name -> {"input": USD per token, "output": USD per token}


@dataclass
class Models:
    scorer: str
    writer: str
    sweep: str


@dataclass
class SweepCfg:
    handles_per_call: int
    discovery_per_day: int
    max_turns: int
    lookback_days: int


@dataclass
class LlmOptions:
    max_tokens: int
    scorer_effort: str | None  # reasoning effort; null for models without reasoning
    writer_effort: str | None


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
    sweep: SweepCfg
    llm: LlmOptions

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.schedule.timezone)
