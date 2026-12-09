"""Seed a fresh database through the same endpoints used by the browser."""

import argparse
import json
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from google.genai.models import Models
from pydantic import SecretStr

from app.config import Settings
from app.demo_cases import SEEDS
from app.main import create_app
from scripts.mock_gemini import generate_content

OUTPUT = Path("demo_output")


@dataclass(repr=False)
class SeedReceipt:
    """An item ID and its transient credential, held only in process memory."""

    item_id: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        """Authenticate a request as this item's submitter."""
        return {"Authorization": f"Bearer {self.token}"}


@contextmanager
def session(database: Path, live: bool = False) -> Iterator[TestClient]:
    """Run an isolated application lifecycle with mock Gemini unless requested."""
    if database.exists():
        raise FileExistsError("Choose a fresh database path for a demo run.")
    settings = Settings(database_path=database, smtp_recipients={}, seed_on_start=False)
    if live and not settings.gemini_api_key:
        raise RuntimeError("Set GEMINI_API_KEY in .env to run live Gemini evaluation.")
    if not live:
        settings = settings.model_copy(update={"gemini_api_key": SecretStr("offline-demo"), "gemini_model": "demo-mock"})
    provider = nullcontext() if live else patch.object(Models, "generate_content", side_effect=generate_content)
    with provider, TestClient(create_app(settings)) as client:
        yield client


def seed(client: TestClient) -> dict[str, SeedReceipt]:
    """Create the 24 records without writing bearer tokens to disk."""
    receipts = {}
    for spec in SEEDS:
        response = client.post(
            f"/{spec.kind}", data=spec.form(), files={"image": ("item.png", spec.photo(), "image/png")}
        )
        if response.status_code != 201:
            raise RuntimeError(f"Could not seed {spec.key} (HTTP {response.status_code}).")
        body = response.json()
        receipts[spec.key] = SeedReceipt(body["id"], body["identity"]["token"])
    return receipts


def output_path(name: str) -> Path:
    """Create a unique path without replacing an existing database."""
    return OUTPUT / f"{name}-{uuid4().hex[:10]}.sqlite3"


def main() -> None:
    """Write a SQLite seed and a manifest that contains only item identifiers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use the configured Gemini API for synthetic data.")
    parser.add_argument("--database", type=Path, help="Fresh SQLite database path.")
    args = parser.parse_args()
    database = args.database or output_path("seed")
    with session(database, args.live) as client:
        receipts = seed(client)
    database.with_suffix(".json").write_text(
        json.dumps({key: value.item_id for key, value in receipts.items()}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Seeded {len(receipts)} submissions in {database}.")


if __name__ == "__main__":
    main()
