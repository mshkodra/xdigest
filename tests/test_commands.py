"""resolve-handles, fetch and spend through the CLI, on fakes."""

import pytest

from xdigest import handles, services
from xdigest.cli import main


@pytest.fixture
def fake_x(monkeypatch):
    fakes = services.fakes()
    monkeypatch.setattr(services, "real", lambda **kw: fakes)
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


def test_score_then_digest_print_without_posting(fake_x, tmp_path, capsys, monkeypatch):
    from xdigest import db as dbmod

    monkeypatch.setenv("SCORER_MODEL", "fake-scorer")
    monkeypatch.setenv("WRITER_MODEL", "fake-writer")
    f = tmp_path / "handles.txt"
    f.write_text("ada_ml\ngradient_gus\neval_eli\nlab_ledger\n")
    main(["resolve-handles", str(f)])
    # Fixture posts are dated 2026-12-18; fetch with no lookback limit so they come in.
    conn = dbmod.connect(dbmod.db_path())
    conn.execute("UPDATE accounts SET since_id = '1'")
    conn.commit()
    conn.close()
    main(["fetch"])
    capsys.readouterr()

    assert main(["score"]) == 0
    assert capsys.readouterr().out.startswith("Scored ")

    monkeypatch.setattr("xdigest.pipeline.cluster.iso", lambda dt: "2000-01-01T00:00:00Z")
    assert main(["digest"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Digest · ") and "SparseRoute" in out
    assert "Digest printed: " in out and "Not posted." in out
    conn = dbmod.connect(dbmod.db_path())
    assert conn.execute("SELECT COUNT(*) FROM digests").fetchone()[0] == 0


def test_discord_check_posts_reacts_and_reads(monkeypatch, capsys):
    from xdigest import services
    from xdigest.notify.discord import DiscordRestNotifier
    from xdigest.notify.fake import FakeDiscordServer

    server = FakeDiscordServer()
    client = DiscordRestNotifier("t", "C1", "42", transport=server, sleep=lambda s: None)
    monkeypatch.setattr(services, "real", lambda **kw: services.Services(None, None, None, client))
    assert main(["discord-check"]) == 0
    assert capsys.readouterr().out.startswith("Discord check passed")
    (msg,) = server.messages.values()
    assert msg["reactions"][0]["emoji"]["name"] == "✅"


def test_accounts_and_miss_commands(fake_x, tmp_path, capsys):
    f = tmp_path / "handles.txt"
    f.write_text("ada_ml\nkernel_kat\n")
    main(["resolve-handles", str(f)])
    capsys.readouterr()
    assert main(["accounts"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "2 active accounts, 2 in all. Numbers are for the last 30 days."
    assert out[2].startswith("@ada_ml") and "core" in out[2]
    assert main(["miss", "https://nowhere.example/x"]) == 0
    assert capsys.readouterr().out.startswith("Missed because no post from your accounts")
