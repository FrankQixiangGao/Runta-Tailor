"""The launch ledger's caps (backend/runta/ledger.py), on the in-memory ledger.
The Firestore ledger keeps the same rules; it is checked on Cloud Run."""

from datetime import datetime, timedelta, timezone

from backend.runta.ledger import Caps, MemoryLedger

START = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
CAPS = Caps(per_day=3, total=10)


def test_three_a_day_and_ten_in_total():
    ledger = MemoryLedger()
    results = [ledger.try_reserve(START + timedelta(days=day), CAPS) for day in range(4) for _ in range(3)]
    # Days 1-3 take 3 each; day 4 takes 1 more, then the total of 10 is reached.
    assert results == [True] * 10 + [False, False]
    assert ledger.launches_left(START + timedelta(days=9), CAPS) == 0


def test_the_daily_count_starts_again_at_midnight_utc():
    ledger = MemoryLedger()
    for _ in range(3):
        ledger.try_reserve(START, CAPS)
    assert ledger.launches_left(START, CAPS) == 0
    assert ledger.launches_left(START + timedelta(days=1), CAPS) == 3


def test_agents_are_due_for_deletion_once_and_only_after_the_wait():
    ledger = MemoryLedger()
    ledger.record_agent("a", START)
    wait = timedelta(minutes=30)
    assert ledger.agents_due(START + timedelta(minutes=29), wait) == []
    assert ledger.agents_due(START + wait, wait) == ["a"]
    ledger.mark_deleted("a")
    assert ledger.agents_due(START + wait, wait) == []
