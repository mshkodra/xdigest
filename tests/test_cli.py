import re

import pytest

from xdigest.cli import LATER, main
from xdigest.db import REPO_ROOT

GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden_dry_run.txt"


def test_dry_run_matches_golden(capsys):
    assert main(["run", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert out == GOLDEN.read_text()


def test_dry_run_has_section_3_1_shape(capsys):
    main(["run", "--dry-run"])
    lines = capsys.readouterr().out.splitlines()
    assert re.fullmatch(r"Digest · \w{3} \d\d:\d\d · \d+ important, \d+ medium, \d+ low", lines[0])
    assert re.fullmatch(
        r"End of digest\. \d+ posts read, \d+ filtered out\. "
        r"Next: \w{3} \d\d:\d\d\. Spend: \d+\.\d\d of 46 USD\.",
        lines[-1],
    )
    assert "Low" in lines and any(line.startswith("Why it matters: ") for line in lines)


def test_init_db_reports_result_first(capsys, tmp_path):
    assert main(["init-db"]) == 0
    assert capsys.readouterr().out.startswith("Database ready at ")
    assert main(["init-db"]) == 0
    assert "Applied 0 new" in capsys.readouterr().out


@pytest.mark.parametrize("command", sorted(LATER))
def test_later_commands_say_which_milestone(command, capsys):
    argv = {
        "resolve-handles": ["handles.txt"],
        "seed-following": ["--out", "f.csv"],
        "miss": ["https://x.com/a/status/1"],
    }.get(command, [])
    assert main([command, *argv]) == 2
    assert f"arrives in milestone {LATER[command]}" in capsys.readouterr().err


def test_seed_following_says_what_to_do_instead(capsys):
    assert main(["seed-following", "--out", "f.csv"]) == 2
    assert "resolve-handles handles.txt" in capsys.readouterr().err


def test_real_run_on_empty_list_fails_with_cause_and_fix(capsys):
    assert main(["run", "--no-deliver"]) == 1
    err = capsys.readouterr().err
    assert err == (
        "Run failed at fetch. Cause: the account list has no core or probation "
        "accounts. Fix: run `xdigest resolve-handles handles.txt`.\n"
    )


def test_report_failure_uses_last_failed_run(capsys):
    main(["run", "--no-deliver"])
    capsys.readouterr()
    assert main(["report-failure"]) == 0
    out, err = capsys.readouterr()
    assert out.startswith("Run failed at fetch. Cause: the account list has no core")
    assert "Not posted to Discord" in err


def test_report_failure_with_explicit_fields(capsys):
    main(["report-failure", "--step", "state", "--cause", "bad key", "--fix", "reset it"])
    assert capsys.readouterr().out == "Run failed at state. Cause: bad key. Fix: reset it.\n"
