def _digest(conn, sent_at):
    conn.execute(
        "INSERT INTO runs (run_id, kind, started_at, status) VALUES (900, 'run', ?, 'ok')",
        (sent_at,),
    )
    conn.execute("INSERT INTO digests (run_id, sent_at) VALUES (900, ?)", (sent_at,))


def test_due_until_the_slot_digest_is_sent(conn, settings):
    from datetime import UTC, datetime

    from xdigest import schedule

    now = datetime(2026, 12, 22, 15, 27, tzinfo=UTC)  # 07:27 Pacific
    assert schedule.last_slot(now, settings).hour == 7
    assert schedule.due(conn, now, settings)[0]
    _digest(conn, "2026-12-22T15:08:00Z")
    ok, why = schedule.due(conn, now, settings)
    assert not ok and "already sent" in why


def test_an_old_digest_does_not_count_and_late_attempts_skip(conn, settings):
    from datetime import UTC, datetime

    from xdigest import schedule

    _digest(conn, "2026-12-22T01:10:00Z")  # the previous evening's digest
    assert schedule.due(conn, datetime(2026, 12, 22, 18, 47, tzinfo=UTC), settings)[0]
    ok, why = schedule.due(conn, datetime(2026, 12, 22, 19, 30, tzinfo=UTC), settings)
    assert not ok and "past the" in why
