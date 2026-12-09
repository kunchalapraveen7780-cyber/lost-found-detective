"""Check that the offline evaluation exercises all labeled scenarios."""

from pathlib import Path

from scripts.evaluate import evaluate, report
from scripts.seed import seed, session


def test_deterministic_evaluation(tmp_path: Path) -> None:
    """Measure synthetic pairs and complete recovery without provider calls."""
    with session(tmp_path / "evaluation.sqlite3") as client:
        metrics = evaluate(client, seed(client), live=False)
    assert metrics["submissions"] == 24
    assert metrics["lost_reports"] == 12
    assert metrics["correct_top"] == 12
    assert metrics["false_matches"] == 0
    assert metrics["fake_attempts"] == metrics["rejected_fake_attempts"] == 8
    assert metrics["completed_pickups"] == 8
    assert "Mock mode" in report(metrics)
