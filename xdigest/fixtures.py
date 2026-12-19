"""Location and loading of the recorded fixtures that back every fake."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from xdigest.db import REPO_ROOT


def fixtures_dir() -> Path:
    return Path(os.environ.get("XDIGEST_FIXTURES") or REPO_ROOT / "tests" / "fixtures")


def load(name: str, directory: Path | None = None) -> Any:
    return json.loads(((directory or fixtures_dir()) / name).read_text())
