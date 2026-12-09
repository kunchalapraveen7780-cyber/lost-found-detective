"""Measure matching and claim outcomes using real application routes."""

import argparse
import json
from typing import Any

from fastapi.testclient import TestClient

from scripts.scenarios import FAKE_ANSWERS, SEEDS, TRUTH
from scripts.seed import OUTPUT, SeedReceipt, output_path, seed, session


class DemoHTTPError(RuntimeError):
    """A failed demo request with only its public HTTP status."""

    def __init__(self, resource: str, status: int) -> None:
        super().__init__(f"Demo request to {resource} returned HTTP {status}.")
        self.status = status


def result(client: TestClient, path: str, owner: SeedReceipt, method: str = "GET", **kwargs: Any) -> Any:
    """Read a successful API response without logging any private payload."""
    response = client.request(method, path, headers=owner.headers, **kwargs)
    if not response.is_success:
        raise DemoHTTPError(path.split("/")[1], response.status_code)
    return response.json()


def claim_cycle(
    client: TestClient, match: dict, owner: SeedReceipt, finder: SeedReceipt,
    fake_answers: list[str], genuine_answers: list[str],
) -> dict:
    """Challenge a fake claim, verify the owner, and finish the pickup on success."""
    prefix = f"/matches/{match['id']}"
    question_set = result(client, prefix + "/verify/start", owner, "POST")
    fail = result(client, prefix + "/verify/answer", owner, "POST", json={"answers": fake_answers})
    passed = None
    pickup = None
    if not fail["passed"]:
        passed = result(client, prefix + "/verify/answer", owner, "POST", json={"answers": genuine_answers})
        if passed["passed"]:
            pickup = result(client, prefix + "/handover", owner)
            path = f"/handover/{pickup['id']}"
            code = result(client, path + "/code", owner, "POST")["code"]
            pickup = result(client, path + "/confirm", finder, "POST", json={"code": code})
    return {"questions": question_set["questions"], "fake_attempt": fail, "genuine_attempt": passed, "pickup": pickup}


def evaluate(client: TestClient, receipts: dict[str, SeedReceipt], *, live: bool) -> dict:
    """Compare ranked matches to labels and score fake claimant rejection."""
    seeds = {spec.key: spec for spec in SEEDS}
    found_keys = {receipt.item_id: key for key, receipt in receipts.items() if key.startswith("F")}
    correct_top = predicted = false_matches = fake_attempts = rejected = confirmed = verification_errors = 0
    evaluated = []
    for key, owner in receipts.items():
        if not key.startswith("L"):
            continue
        candidates = result(client, f"/lost/{owner.item_id}/matches", owner)
        predicted_keys = [found_keys[match["found_item_id"]] for match in candidates]
        expected = TRUTH.get(key)
        correct_top += (predicted_keys[0] if predicted_keys else None) == expected
        predicted += len(predicted_keys)
        false_matches += sum(found != expected for found in predicted_keys)
        outcome = {"report": key, "expected": expected, "predictions": predicted_keys}
        evaluated.append(outcome)
        if expected is None or expected not in predicted_keys:
            continue
        candidate = candidates[predicted_keys.index(expected)]
        try:
            cycle = claim_cycle(
                client, candidate, owner, receipts[expected],
                FAKE_ANSWERS[fake_attempts % len(FAKE_ANSWERS)], list(seeds[expected].clues),
            )
        except DemoHTTPError as exc:
            if not live:
                raise
            verification_errors += 1
            outcome["verification_error"] = exc.status
            continue
        fake_attempts += 1
        rejected += not cycle["fake_attempt"]["passed"]
        confirmed += cycle["pickup"] is not None
    return {
        "mode": "live" if live else "mock",
        "submissions": len(receipts),
        "lost_reports": len(evaluated),
        "labeled_pairs": len(TRUTH),
        "correct_top": correct_top,
        "predicted_pairs": predicted,
        "false_matches": false_matches,
        "fake_attempts": fake_attempts,
        "rejected_fake_attempts": rejected,
        "completed_pickups": confirmed,
        "verification_errors": verification_errors,
        "match_accuracy": correct_top / len(evaluated),
        "false_match_rate": false_matches / predicted if predicted else None,
        "fake_claimer_rejection_rate": rejected / fake_attempts if fake_attempts else None,
        "cases": evaluated,
    }


def report(metrics: dict) -> str:
    """Format results with denominators and the scope of the synthetic data."""
    def ratio(value: float | None) -> str:
        return "unmeasured" if value is None else f"{value:.1%}"

    return (
        "# Lost & Found Detective evaluation\n\n"
        f"Mode **{metrics['mode']}** · {metrics['submissions']} synthetic submissions\n\n"
        "| Metric | Result | Denominator |\n| --- | ---: | --- |\n"
        f"| Top-1 match accuracy | {ratio(metrics['match_accuracy'])} | {metrics['lost_reports']} lost reports, including correct no-match cases |\n"
        f"| False-match rate | {ratio(metrics['false_match_rate'])} | {metrics['predicted_pairs']} returned pairs |\n"
        f"| Fake-claimer rejection rate | {ratio(metrics['fake_claimer_rejection_rate'])} | {metrics['fake_attempts']} fake attempts on returned true pairs |\n"
        f"| Completed pickups | {metrics['completed_pickups']} | {metrics['labeled_pairs']} labeled pairs |\n"
        f"| Verification runs with HTTP errors | {metrics['verification_errors']} | returned true pairs |\n\n"
        "Mock mode uses deterministic word overlap and clue matching. These results measure "
        "the synthetic workflow. Live Gemini performance requires a live evaluation.\n"
    )


def main() -> None:
    """Run evaluation and save reproducible JSON and Markdown summaries."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Send synthetic data to the configured Gemini API.")
    args = parser.parse_args()
    with session(output_path("evaluation"), args.live) as client:
        metrics = evaluate(client, seed(client), live=args.live)
    (OUTPUT / "evaluation.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    markdown = report(metrics)
    (OUTPUT / "evaluation.md").write_text(markdown, encoding="utf-8")
    print(markdown)


if __name__ == "__main__":
    main()
