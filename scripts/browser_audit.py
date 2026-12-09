"""Drive the full report-to-pickup flow in Chromium, run axe on every page, and probe for XSS.

Usage (dev only, not part of the app's runtime):
    pip install playwright axe-playwright-python
    python -m playwright install chromium
    python -m scripts.browser_audit http://127.0.0.1:8000 [--screenshots qa_screenshots]

The flow submits HTML/JS payloads in the description and location. Any JavaScript
dialog, any axe violation, or any payload rendered as markup fails the run.
"""

import argparse
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from axe_playwright_python.sync_playwright import Axe
from PIL import Image, ImageDraw
from playwright.sync_api import Browser, Page, expect, sync_playwright

PAYLOADS = ("<script>alert(1)</script>", "<img src=x onerror=alert(1)>")
VIEWPORTS = {"desktop": (1280, 900), "mobile": (390, 844)}
STATIC_PAGES = (
    "/", "/demo", "/report/lost", "/report/found", "/my-matches", "/claim", "/pickup", "/agent-activity",
)
CLUES = ("red stitching inside coin pouch", "faded cinema ticket behind card")


class Audit:
    """Collect axe violations, dialogs, and check outcomes across pages."""

    def __init__(self, base: str, shots: Path | None) -> None:
        self.base = base.rstrip("/")
        self.shots = shots
        self.axe = Axe()
        self.failures: list[str] = []
        self.passes: list[str] = []

    def check(self, condition: bool, label: str) -> None:
        (self.passes if condition else self.failures).append(label)
        print(("PASS " if condition else "FAIL ") + label)

    def watch(self, page: Page, who: str) -> None:
        def dialog(d) -> None:
            self.check(False, f"{who}: unexpected JS dialog '{d.message}' on {page.url}")
            d.dismiss()

        page.on("dialog", dialog)

    def scan(self, page: Page, label: str) -> None:
        page.wait_for_load_state("networkidle")
        result = self.axe.run(page)
        violations = result.response["violations"]
        details = "; ".join(
            f"{v['id']} ({v['impact']}): {', '.join(n['target'][0] for n in v['nodes'][:3])}" for v in violations
        )
        self.check(not violations, f"axe {label}" + (f" -> {details}" if details else ""))
        if self.shots:
            self.shots.mkdir(parents=True, exist_ok=True)
            name = label.replace("/", "_").replace(" ", "_").replace("?", "_")
            page.screenshot(path=self.shots / f"{name}.png", full_page=True)


def photo(path: Path) -> Path:
    image = Image.new("RGB", (640, 480), (20, 20, 24))
    draw = ImageDraw.Draw(image)
    draw.rectangle((140, 140, 500, 340), fill=(15, 15, 15), outline=(120, 30, 30), width=6)
    draw.text((180, 220), "wallet", fill=(200, 200, 200))
    image.save(path, format="JPEG", quality=90)
    return path


def report(page: Page, audit: Audit, kind: str, when: datetime, image: Path, lat: float, lon: float) -> None:
    page.goto(f"{audit.base}/report/{kind}")
    visible = "Wallet. Black leather wallet " + " ".join(PAYLOADS)
    page.fill("#description", visible + " Private ownership evidence: " + "; ".join(CLUES))
    page.set_input_files("#image", str(image))
    page.fill("#occurred_at", when.strftime("%Y-%m-%dT%H:%M"))
    page.fill("#location", "Library gate " + " ".join(PAYLOADS))
    page.click("summary")
    page.fill("#latitude", str(lat))
    page.fill("#longitude", str(lon))
    page.click("button[type=submit]")
    expect(page.locator("#report-result")).to_contain_text("Report saved", timeout=60_000)


def flow(browser: Browser, audit: Audit, name: str, size: tuple[int, int], image: Path) -> None:
    owner_ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
    finder_ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
    owner, finder = owner_ctx.new_page(), finder_ctx.new_page()
    audit.watch(owner, f"{name} owner")
    audit.watch(finder, f"{name} finder")
    lost_at = datetime.now() - timedelta(hours=3)
    report(owner, audit, "lost", lost_at, image, 13.0827, 80.2707)
    audit.scan(owner, f"{name} /report/lost after submit")
    report(finder, audit, "found", lost_at + timedelta(hours=1, minutes=30), image, 13.0830, 80.2710)

    owner.goto(f"{audit.base}/my-matches")
    cards = owner.locator(".match-card")
    for _ in range(20):
        expect(owner.locator("#refresh-matches")).to_be_enabled(timeout=30_000)
        try:
            expect(cards.first).to_be_visible(timeout=3000)
            break
        except AssertionError:
            owner.click("#refresh-matches")
    audit.check(cards.count() > 0, f"{name}: match appears in My Matches")
    option = owner.locator("#report-id option").first.text_content() or ""
    audit.check(all(p in option for p in PAYLOADS), f"{name}: My Matches shows location payload as plain text")
    audit.check(owner.locator("#report-id img, #content script:not([src])").count() == 0,
                f"{name}: no injected elements in My Matches")
    audit.scan(owner, f"{name} /my-matches with match")

    owner.goto(f"{audit.base}/agent-activity")
    audit.scan(owner, f"{name} /agent-activity")
    audit.check(owner.locator("#activity-list img").count() == 0, f"{name}: activity log renders no injected markup")

    owner.goto(f"{audit.base}/my-matches")
    owner.locator(".match-card a.button").first.click()
    expect(owner.locator("#answer-0")).to_be_visible(timeout=60_000)
    audit.scan(owner, f"{name} /claim with questions")
    owner.fill("#answer-0", "There is " + CLUES[0])
    owner.fill("#answer-1", "Behind the card: " + CLUES[1])
    owner.fill("#answer-2", "Nothing else")
    owner.click("#claim-form button")
    next_link = owner.get_by_role("link", name="View pickup details")
    expect(next_link).to_be_visible(timeout=60_000)
    next_link.click()
    expect(owner.locator("#issue-code")).to_be_visible(timeout=30_000)
    audit.scan(owner, f"{name} /pickup owner")
    owner.click("#issue-code")
    code = (owner.locator(".pickup-code").text_content(timeout=30_000) or "").strip()
    audit.check(len(code) == 6 and code.isdigit(), f"{name}: owner receives six-digit pickup code")

    finder.goto(f"{audit.base}/pickup")
    finder.locator("#inbox a[href^='/pickup?id=']").first.click(timeout=30_000)
    expect(finder.locator("#code")).to_be_visible(timeout=30_000)
    audit.scan(finder, f"{name} /pickup finder")
    finder.fill("#code", "000000" if code != "000000" else "111111")
    finder.click("#finder-actions button")
    expect(finder.locator("#form-errors")).not_to_be_empty(timeout=30_000)
    audit.check(True, f"{name}: wrong pickup code is rejected")
    finder.fill("#code", code)
    finder.click("#finder-actions button")
    expect(finder.locator("#pickup-status")).to_contain_text("confirmed", timeout=30_000)
    audit.check(True, f"{name}: correct pickup code marks item returned")
    audit.scan(finder, f"{name} /pickup finder after return")
    owner_ctx.close()
    finder_ctx.close()


def labelled_fields(browser: Browser, audit: Audit) -> None:
    """Confirm each report field is in the accessibility tree with its name and hint."""
    page = browser.new_page()
    for kind in ("lost", "found"):
        page.goto(f"{audit.base}/report/{kind}")
        when = page.get_by_label(f"Date and time {kind}")
        audit.check(when.count() == 1 and when.get_attribute("type") == "datetime-local",
                    f"/report/{kind}: datetime field found by its label")
        expect(when).to_have_accessible_description("Use the time shown in your browser's local timezone.")
        for label in ("Description", "Photo", "Place or landmark", "Latitude", "Longitude"):
            audit.check(page.get_by_label(label, exact=True).count() == 1, f"/report/{kind}: '{label}' labelled")
    page.close()


def oversized(browser: Browser, audit: Audit) -> None:
    page = browser.new_page()
    audit.watch(page, "oversize")
    page.goto(f"{audit.base}/report/lost")
    big = {"name": "big.jpg", "mimeType": "image/jpeg", "buffer": b"\xff\xd8" + b"0" * (5 * 1024 * 1024 + 10)}
    page.set_input_files("#image", files=[big])
    expect(page.locator("#image-status")).to_have_text("Photo must be 5 MB or smaller. Choose a smaller photo.")
    audit.check(page.get_attribute("#image", "aria-invalid") == "true", "oversize: photo field marked invalid")
    audit.scan(page, "oversize /report/lost with error")
    page.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--skip-flow", action="store_true")
    args = parser.parse_args()
    audit = Audit(args.base, args.screenshots)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as playwright:
        image = photo(Path(tmp) / "wallet.jpg")
        browser = playwright.chromium.launch()
        for name, (width, height) in VIEWPORTS.items():
            page = browser.new_page(viewport={"width": width, "height": height})
            audit.watch(page, name)
            for path in STATIC_PAGES:
                page.goto(audit.base + path)
                audit.scan(page, f"{name} {path}")
            page.close()
            if not args.skip_flow:
                flow(browser, audit, name, (width, height), image)
        labelled_fields(browser, audit)
        oversized(browser, audit)
        browser.close()
    print(f"\n{len(audit.passes)} passed, {len(audit.failures)} failed")
    for failure in audit.failures:
        print("  FAIL", failure)
    return 1 if audit.failures else 0


if __name__ == "__main__":
    sys.exit(main())
