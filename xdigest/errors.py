"""Errors that carry a cause and one fix, so every failure message can state both."""


class XDigestError(Exception):
    """Base error. `str()` gives the user-facing line: result, cause, fix."""

    def __init__(self, cause: str, fix: str):
        super().__init__(cause)
        self.cause = cause
        self.fix = fix

    def __str__(self) -> str:
        return f"{self.cause}. Fix: {self.fix}."


class ConfigError(XDigestError):
    """A bad or missing setting. `key` names the setting, e.g. `digest.low_max`."""

    def __init__(self, key: str, problem: str, fix: str = "edit config.yaml"):
        super().__init__(f"{key} {problem}", fix)
        self.key = key

    def __str__(self) -> str:
        return f"Config error: {self.cause}. Fix: {self.fix}."


class StepError(XDigestError):
    """A pipeline step failed. Recorded on the `runs` row and posted by report-failure."""

    def __init__(self, step: str, cause: str, fix: str):
        super().__init__(cause, fix)
        self.step = step

    def __str__(self) -> str:
        return f"Run failed at {self.step}. Cause: {self.cause}. Fix: {self.fix}."


class MessageError(Exception):
    """A bot message broke a rule from section 3 of the system overview."""
