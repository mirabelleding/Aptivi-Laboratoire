from pathlib import Path

from aptivi.interfaces.ui.dashboard import generate_dashboard


def test_dashboard_reads_pipeline_projection(seed_job, tmp_path):
    seed_job(
        "https://example.com/high",
        title="<Developer>",
        score=8,
    )

    seed_job(
        "https://example.com/unscored",
        title="Unscored position",
        score=None,
    )

    path = generate_dashboard(
        str(tmp_path / "dashboard.html"),
    )
    html = Path(path).read_text(encoding="utf-8")

    assert "&lt;Developer&gt;" in html
    assert "Unscored position" not in html
    assert "2 jobs &middot; 1 strong fit" in html
