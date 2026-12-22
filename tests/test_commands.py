"""resolve-handles, fetch and spend through the CLI, on fakes."""

import pytest

from xdigest import handles, services
from xdigest.cli import main


@pytest.fixture
def fake_x(monkeypatch):
    fakes = services.fakes()
    monkeypatch.setattr(services, "real", lambda deliver: fakes)
    return fakes


def test_parse_handles():
    text = "@ada_ml\nkernel_kat  # systems\n\nADA_ML\nhttps://x.com/eval_eli\nnot a handle!\n"
    assert handles.parse(text) == (["ada_ml", "kernel_kat", "eval_eli"], ["not a handle!"])


def test_resolve_handles_adds_core_accounts_and_bills_user_reads(fake_x, tmp_path, capsys):
    f = tmp_path / "handles.txt"
    f.write_text("ada_ml\nkernel_kat\nnobody_here\n")
    assert main(["resolve-handles", str(f)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Added 2 core account(s): @ada_ml, @kernel_kat.")
    assert "Not found on X: @nobody_here." in out and "Cost: 0.020 USD." in out

    assert main(["resolve-handles", str(f)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Added 0 core account(s).")
    assert "Already on the list: @ada_ml, @kernel_kat." in out


def test_resolve_handles_missing_file(capsys):
    assert main(["resolve-handles", "nope.txt"]) == 1
    assert "nope.txt was not found" in capsys.readouterr().err


def test_fetch_then_spend(fake_x, tmp_path, capsys):
    f = tmp_path / "handles.txt"
    f.write_text("ada_ml\ngradient_gus\n")
    main(["resolve-handles", str(f)])
    capsys.readouterr()
    assert main(["fetch"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Fetched ") and "from 2 accounts" in out and "Budget level 0." in out

    assert main(["spend"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Spend this month: ")
    assert out[1].startswith("X API: ") and "(budget level " in out[1]
    assert any(
        line.startswith("X API, last 48 hours: ") and "user reads" in line and "post reads" in line
        for line in out
    )
    assert any(line.startswith("Posts per account per day: ") for line in out)


def test_fetch_on_empty_list_says_how_to_fix(fake_x, capsys):
    assert main(["fetch"]) == 1
    assert "resolve-handles" in capsys.readouterr().err
