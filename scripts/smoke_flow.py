"""End-to-end API check of report -> match -> verify -> pickup against a running server.

Usage: python -m scripts.smoke_flow https://SERVICE-URL [--wait 60]

Four separate accounts are used: a finder, an impostor who fails verification three
times, the genuine owner who passes, and a late claimant who must be refused once the
item has been returned. Tokens and pickup codes are held in memory only and never printed.
"""

import argparse
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO

import httpx
from PIL import Image, ImageDraw

VISIBLE = "Wallet. Black leather bifold wallet with a scuffed corner and a silver zip pocket."
CLUES = ("red stitching inside the coin pouch", "faded cinema ticket tucked behind the library card")
SEPARATOR = " Private ownership evidence: "
WRONG = ["It is completely empty inside", "Blue plastic with a cartoon sticker", "No marks at all"]
RIGHT = [
    "There is red stitching inside the coin pouch",
    "A faded cinema ticket tucked behind the library card",
    "Black leather with a scuffed corner",
]
LAT, LON = 13.0827, 80.2707


class Flow:
    def __init__(self, base: str, wait: int) -> None:
        self.http = httpx.Client(base_url=base.rstrip("/"), timeout=90, follow_redirects=False)
        self.wait = wait
        self.failures = 0
        self.secrets = (*CLUES, *RIGHT, *WRONG)
        self.calls = 0

    def check(self, ok: bool, label: str, detail: str = "") -> bool:
        print(("PASS " if ok else "FAIL ") + label + (f"  [{detail}]" if detail else ""))
        self.failures += not ok
        return ok

    def call(self, method: str, path: str, token: str | None = None, **kwargs) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = self.http.request(method, path, headers=headers, **kwargs)
        body = response.text
        if any(secret.casefold() in body.casefold() for secret in self.secrets):
            self.check(False, f"no private clue or answer in {method} {path}", "leaked text found")
        self.calls += 1
        return response

    def identity(self) -> str:
        response = self.call("POST", "/identity")
        self.check(response.status_code == 201, "POST /identity", str(response.status_code))
        return response.json()["token"]

    def report(self, kind: str, token: str, when: datetime, private: bool, lat: float, lon: float) -> str:
        image = Image.new("RGB", (800, 600), (30, 30, 34))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((180, 170, 620, 430), radius=24, fill=(12, 12, 12), outline=(90, 90, 90), width=5)
        draw.rectangle((520, 190, 600, 410), fill=(170, 170, 175))
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=90)
        description = VISIBLE + (SEPARATOR + "; ".join(CLUES) if private else "")
        response = self.call(
            "POST", f"/{kind}", token,
            data={"description": description, "location": "Central library gate",
                  "occurred_at": when.isoformat(), "latitude": str(lat), "longitude": str(lon)},
            files={"image": ("wallet.jpg", buffer.getvalue(), "image/jpeg")},
        )
        body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
        self.check(response.status_code == 201, f"POST /{kind} with JPEG", f"{response.status_code} "
                   f"category={body.get('details', {}).get('category')} analysis={body.get('analysis')}")
        return body.get("id", "")

    def wait_for_match(
        self, lost_id: str, token: str, label: str, found_id: str, expect: bool = True,
    ) -> str | None:
        deadline = time.monotonic() + (self.wait if expect else min(self.wait, 30))
        polls = 0
        bad = []
        match_id = None
        while time.monotonic() < deadline:
            polls += 1
            matches = self.call("GET", f"/lost/{lost_id}/matches", token)
            inbox = self.call("GET", "/notifications", token)
            if matches.status_code != 200 or inbox.status_code != 200:
                bad.append(f"{matches.status_code}/{inbox.status_code}")
            mine = [m for m in matches.json() if m["found_item_id"] == found_id] if matches.status_code == 200 else []
            if mine:
                match = mine[0]
                match_id = match["id"]
                print(f"     {label}: match after {polls} polls, score={match['score']:.2f}")
                break
            time.sleep(3)
        self.check(not bad, f"{label}: token valid on every 3 s poll", f"{polls} polls, errors={bad}")
        if expect:
            self.check(match_id is not None, f"{label}: match appeared within {self.wait}s")
        return match_id

    def inbox(self, who: str, token: str) -> list[str]:
        response = self.call("GET", "/notifications", token)
        events = [n["event"] for n in response.json()] if response.status_code == 200 else []
        print(f"     inbox {who}: HTTP {response.status_code} {events}")
        return events


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("--wait", type=int, default=60)
    args = parser.parse_args()
    flow = Flow(args.base, args.wait)
    now = datetime.now(UTC)
    lost_at, found_at = now - timedelta(hours=3), now - timedelta(hours=1, minutes=30)

    health = flow.call("GET", "/health")
    flow.check(health.status_code == 200, "GET /health", f"{health.status_code} {health.text}")

    finder = flow.identity()
    found_id = flow.report("found", finder, found_at, True, LAT + 0.0003, LON + 0.0003)

    impostor = flow.identity()
    impostor_lost = flow.report("lost", impostor, lost_at, False, LAT, LON)
    impostor_match = flow.wait_for_match(impostor_lost, impostor, "impostor", found_id)
    flow.inbox("finder", finder)
    flow.inbox("impostor", impostor)
    if impostor_match:
        start = flow.call("POST", f"/matches/{impostor_match}/verify/start", impostor)
        flow.check(start.status_code == 200 and len(start.json().get("questions", [])) == 3,
                   "impostor verify/start returns 3 questions", str(start.status_code))
        codes = []
        for attempt in range(3):
            result = flow.call("POST", f"/matches/{impostor_match}/verify/answer", impostor, json={"answers": WRONG})
            codes.append(f"{result.status_code}:{result.json().get('passed') if result.status_code == 200 else ''}")
            if attempt < 2:
                flow.call("POST", f"/matches/{impostor_match}/verify/start", impostor)
        flow.check(all(c.startswith("200:False") for c in codes), "3 wrong answers are rejected", ", ".join(codes))
        locked = flow.call("POST", f"/matches/{impostor_match}/verify/start", impostor)
        flow.check(locked.status_code == 423, "impostor is locked out", f"{locked.status_code} {locked.text}")
        flow.inbox("impostor", impostor)

    owner = flow.identity()
    owner_lost = flow.report("lost", owner, lost_at + timedelta(minutes=10), False, LAT, LON)
    owner_match = flow.wait_for_match(owner_lost, owner, "owner", found_id)
    flow.inbox("owner", owner)
    if not owner_match:
        return 1
    start = flow.call("POST", f"/matches/{owner_match}/verify/start", owner)
    flow.check(start.status_code == 200, "owner verify/start", str(start.status_code))
    answer = flow.call("POST", f"/matches/{owner_match}/verify/answer", owner, json={"answers": RIGHT})
    flow.check(answer.status_code == 200 and answer.json().get("passed") is True,
               "correct answers verify ownership", f"{answer.status_code} {answer.text}")
    flow.inbox("owner", owner)
    flow.inbox("finder", finder)

    pickup = flow.call("GET", f"/matches/{owner_match}/handover", owner)
    flow.check(pickup.status_code == 200, "owner reads pickup", str(pickup.status_code))
    if pickup.status_code != 200:
        return 1
    handover = pickup.json()
    flow.check(handover["calendar_url"].startswith("https://calendar.google.com"), "Google Calendar link present")
    issued = flow.call("POST", f"/handover/{handover['id']}/code", owner)
    flow.check(issued.status_code == 200, "owner issues pickup code", str(issued.status_code))
    code = issued.json()["code"]
    wrong_code = "000000" if code != "000000" else "111111"
    wrong = flow.call("POST", f"/handover/{handover['id']}/confirm", finder, json={"code": wrong_code})
    flow.check(wrong.status_code == 409, "wrong OTP is rejected", f"{wrong.status_code} {wrong.text}")
    right = flow.call("POST", f"/handover/{handover['id']}/confirm", finder, json={"code": code})
    flow.check(right.status_code == 200 and right.json().get("resolved_at") is not None,
               "correct OTP marks item returned", str(right.status_code))
    again = flow.call("POST", f"/handover/{handover['id']}/code", owner)
    flow.check(again.status_code == 409, "no new code after return", f"{again.status_code} {again.text}")
    flow.inbox("owner", owner)
    flow.inbox("finder", finder)

    late = flow.identity()
    late_lost = flow.report("lost", late, lost_at + timedelta(minutes=20), False, LAT, LON)
    late_match = flow.wait_for_match(late_lost, late, "late claimant", found_id, expect=False)
    if late_match:
        late_start = flow.call("POST", f"/matches/{late_match}/verify/start", late)
        late_answer = flow.call("POST", f"/matches/{late_match}/verify/answer", late, json={"answers": RIGHT})
        refused = late_answer.status_code != 200 or late_answer.json().get("passed") is False
        flow.check(late_start.status_code < 500 and late_answer.status_code < 500 and refused,
                   "second claim on returned item is refused",
                   f"start={late_start.status_code} answer={late_answer.status_code} {late_answer.text}")
    else:
        flow.check(True, "second claim on returned item is refused", "returned item is no longer offered as a match")
    late_relock = flow.call("POST", f"/matches/{impostor_match}/verify/start", impostor) if impostor_match else None
    if late_relock is not None:
        flow.check(late_relock.status_code in (404, 409, 423), "impostor still cannot claim the returned item",
                   str(late_relock.status_code))
    flow.inbox("late claimant", late)

    print(f"\n{'ALL PASSED' if not flow.failures else str(flow.failures) + ' FAILED'} against {args.base} "
          f"(found item {found_id[:8]})")
    print(json.dumps({"base": args.base, "failures": flow.failures}))
    return 1 if flow.failures else 0


if __name__ == "__main__":
    sys.exit(main())
