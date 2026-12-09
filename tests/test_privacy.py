"""Verify redaction, the placeholder and finder-only image access."""

import json
from io import BytesIO
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from google.genai import types
from PIL import Image, ImageDraw

from app.models import IntakeResult


def test_public_copy_and_finder_only_original(client: TestClient, gemini_call: MagicMock) -> None:
    """Replace the protected pixels and restrict the raw image to its owner."""
    candidate = gemini_call.return_value.candidates[0]
    details = json.loads(candidate.content.parts[0].text)
    details["sensitive_regions"] = [
        {"kind": "name", "left": 0.25, "top": 0.25, "right": 0.75, "bottom": 0.75}
    ]
    candidate.content.parts = [types.Part(text=json.dumps(details))]
    source = Image.new("RGB", (80, 80), "white")
    ImageDraw.Draw(source).rectangle((20, 20, 38, 59), fill="black")
    buffer = BytesIO()
    source.save(buffer, format="PNG")
    upload = buffer.getvalue()
    form = {"description": "Wallet", "location": "Desk", "occurred_at": "2026-12-01T10:00:00Z"}
    created = client.post("/found", data=form, files={"image": ("wallet.png", upload, "image/png")})
    assert created.status_code == 201, created.text
    receipt = created.json()
    assert "sensitive_regions" not in receipt["details"]
    path = f"/found/{receipt['id']}/image"
    public = client.get(path)
    assert public.headers["X-Image-Status"] == "available"
    with Image.open(BytesIO(public.content)) as redacted:
        assert redacted.getpixel((30, 40)) == redacted.getpixel((45, 40))
        assert redacted.getpixel((30, 40)) != source.getpixel((30, 40))
    assert client.get(f"{path}/original").status_code == 401
    stranger = client.post("/identity").json()["token"]
    assert client.get(f"{path}/original", headers={"Authorization": f"Bearer {stranger}"}).status_code == 404
    owner = receipt["identity"]["token"]
    private = client.get(f"{path}/original", headers={"Authorization": f"Bearer {owner}"})
    assert private.content == upload
    assert private.headers["Cache-Control"] == "no-store"

    details.pop("sensitive_regions")
    candidate.content.parts = [types.Part(text=json.dumps(details))]
    withheld = client.post(
        "/found", data={**form, "description": "Other wallet"},
        files={"image": ("wallet.png", upload, "image/png")},
    )
    preview = client.get(f"/found/{withheld.json()['id']}/image")
    assert preview.headers["X-Image-Status"] == "withheld"
    assert preview.content != upload


def test_intake_receipt_removes_duplicated_private_clues() -> None:
    """Suppress a private clue even if the model repeated it in a public attribute."""
    item = IntakeResult(
        category="wallet", color="blue", brand="BRASS-RING",
        unique_marks=["Scuffed corner", "The BRASS RING under the lining."],
        hidden_details=["brass ring"],
    )
    preview = item.public_details()
    assert preview.brand is None
    assert preview.unique_marks == ["Scuffed corner"]
