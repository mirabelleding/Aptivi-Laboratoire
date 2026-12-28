from aptivi.config import paths as config_paths
from aptivi.domain.knowledge.store import Memory, count_open_issues


def test_count_open_issues_without_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(config_paths, "APP_DIR", tmp_path)

    assert count_open_issues() == 0
    assert not Memory().database.exists()


def test_count_open_issues_uses_database_not_markdown(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(config_paths, "APP_DIR", tmp_path)
    memory = Memory()

    with memory._transaction() as connection:
        connection.executemany(
            'INSERT INTO issues (id, category, title, detail, occurrences, resolved) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            [
                ("one", "applicant_knowledge", "One", "Detail", 10, 0),
                ("two", "technical", "Two", "Detail", 5, 0),
                ("three", "instructions", "Three", "Detail", 2, 1),
            ],
        )

    assert not memory.open_issues.exists()
    assert count_open_issues() == 2

    with memory._transaction() as connection:
        connection.execute(
            "UPDATE issues SET resolved=1 WHERE id='one'",
        )

    assert count_open_issues() == 1


def test_count_open_issues_unavailable_database(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(config_paths, "APP_DIR", tmp_path)
    memory = Memory()
    memory.database.parent.mkdir(parents=True, exist_ok=True)
    memory.database.write_text("not a database")

    assert count_open_issues() is None
