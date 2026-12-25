import sqlite3

from guide.memory import Memory


def test_spending_is_split_by_what_it_was_for(memory):
    memory.add_spend(0.01)
    memory.add_spend(0.03, "Voice")
    memory.add_spend(0.01)
    assert list(memory.spent_on().items()) == [("Voice", 0.03), ("Thinking", 0.02)]
    assert abs(sum(memory.spent_on().values()) - memory.spent()) < 1e-12


def test_a_file_from_an_older_version_still_opens(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE spend(at TEXT, usd REAL)")
        db.execute("INSERT INTO spend VALUES('2026-12-24', 0.2)")
    for _ in range(2):  # opening it again must not add the column twice
        memory = Memory(path)
    memory.add_spend(0.1)
    assert memory.spent_on() == {"Earlier": 0.2, "Thinking": 0.1}


def test_uses_this_month(memory):
    assert memory.uses("google search") == 0
    for _ in range(3):
        memory.count_use("google search", 2)
    assert memory.uses("google search") == 2
