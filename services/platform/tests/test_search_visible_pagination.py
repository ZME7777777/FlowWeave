"""Visible result pagination must not stop at hidden-envelope candidates."""

from flowweave.modules.agent_sessions.application import search


def test_filtered_candidate_pages_fill_visible_capacity(monkeypatch):
    calls = []
    pages = iter([([], "one"), ([{"event_id": "a"}], "two"), ([{"event_id": "b"}], "three")])

    def batch(db, request, *, cursor, limit):
        calls.append((cursor, limit))
        return next(pages)

    monkeypatch.setattr(search, "_hit_batch", batch)
    results, cursor = search._hits(None, None, cursor=None, limit=2)
    assert [hit["event_id"] for hit in results] == ["a", "b"]
    assert cursor == "three"
    assert calls == [(None, 2), ("one", 2), ("two", 1)]


def test_filtered_pages_exhaust_or_preserve_bounded_continuation(monkeypatch):
    monkeypatch.setattr(search, "_hit_batch", lambda *a, **k: ([], None))
    assert search._hits(None, None, cursor=None, limit=20) == ([], None)
    calls = []

    def batch(*args, **kwargs):
        calls.append(kwargs)
        return [], str(len(calls))

    monkeypatch.setattr(search, "_hit_batch", batch)
    assert search._hits(None, None, cursor=None, limit=20) == ([], "10")
    assert len(calls) == 10
