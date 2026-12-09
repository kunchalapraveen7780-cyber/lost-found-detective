"""Exercise matching, one failed claim, a verified pickup, and notifications."""

import json

from scripts.evaluate import claim_cycle, result
from scripts.scenarios import FAKE_ANSWERS, SEEDS
from scripts.seed import OUTPUT, output_path, seed, session


def main() -> None:
    """Run offline and save safe sample responses without credentials or OTPs."""
    with session(output_path("demo")) as client:
        receipts = seed(client)
        owner, finder = receipts["L01"], receipts["F01"]
        candidates = result(client, f"/lost/{owner.item_id}/matches", owner)
        match = next(item for item in candidates if item["found_item_id"] == finder.item_id)
        clues = next(spec.clues for spec in SEEDS if spec.key == "F01")
        cycle = claim_cycle(client, match, owner, finder, FAKE_ANSWERS[0], list(clues))
        output = {
            "match": match, **cycle, "notifications": result(client, "/notifications", owner),
        }
    if cycle["fake_attempt"]["passed"] or not cycle["pickup"] or not cycle["pickup"]["resolved_at"]:
        raise RuntimeError("The offline demo did not reach the expected recovery outcome.")
    destination = OUTPUT / "demo.json"
    destination.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(f"Completed the offline demo. Saved sample responses to {destination}.")


if __name__ == "__main__":
    main()
