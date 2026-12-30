import threading

from chassis_app import store


def test_many_writers_at_once_lose_nothing_and_never_mix(connection):
    """Eight threads write at the same time: their own cards, plus one card they all fight over."""
    store.put(connection, "records", "shared", {"type": "venture", "title": "Shared"}, store.SYSTEM)
    errors, wins = [], []

    def work(n):
        actor = store.Actor(f"user-{n}", f"Person {n}")
        try:
            for i in range(20):
                store.put(connection, "records", f"card-{n}-{i}", {"type": "task", "title": f"Card {n}.{i}"}, actor)
                seen = store.get(connection, "records", "shared")["version"]
                try:
                    store.patch(connection, "records", "shared", {"title": f"By {n} at {i}"}, actor, expected_version=seen)
                    wins.append(n)
                except store.Conflict:
                    pass
        except Exception as exc:  # anything else is a real failure
            errors.append(repr(exc))

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(store.list_docs(connection, "records")) == 161
    shared = store.get(connection, "records", "shared")
    assert shared["version"] == 1 + len(wins)
    entries = store.history(connection, doc_id="shared", limit=500)
    assert len(entries) == 1 + len(wins)
    assert [entry["after"]["version"] for entry in reversed(entries)] == list(range(1, 2 + len(wins)))
    seqs = [row["seq"] for row in connection.execute("SELECT seq FROM history ORDER BY seq")]
    assert seqs == list(range(1, len(seqs) + 1)) and len(seqs) == 161 + len(wins)
