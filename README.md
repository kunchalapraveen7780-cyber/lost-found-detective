# Lost & Found Detective

This FastAPI backend accepts lost-item reports and found-item submissions. The intake agent sends one validated image and its description to Gemini, validates the structured JSON with Pydantic, and stores the full submission in SQLite. Gemini extracts `category`, `color`, `brand`, `unique_marks`, and `hidden_details`.

The database retains the original image, description, event timestamp, and location for future matching. Ownership clues in `hidden_details` stay in the database and are omitted from intake receipts. The `Match` and `VerificationSession` models define records for the next stage. SQLite implements the `ItemRepository` interface so a Firestore adapter can be added later.

## Run locally

From the project root, use Python 3.12 or newer. In PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set `GEMINI_API_KEY` in `.env` and run the server. `GEMINI_MODEL` defaults to `gemini-3.5-flash-lite`, and `DATABASE_PATH` defaults to `data/detective.sqlite3`. [Create a Gemini API key](https://aistudio.google.com/api-keys) · [Gemini model reference](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite)

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Open the interactive API docs to submit a report from your browser. [Local API docs](http://127.0.0.1:8000/docs)

## Submit a report

`POST /lost` and `POST /found` accept the same required `multipart/form-data` fields.

| Field | Format |
| --- | --- |
| `description` | Item description, 1–2,000 characters |
| `location` | Where the item was lost or found, 1–250 characters |
| `occurred_at` | Event timestamp with a timezone, such as `2026-12-01T10:15:00+05:30` |
| `image` | JPEG (`.jpg` or `.jpeg`) or PNG (`.png`), up to 5 MiB (5,242,880 bytes) and 20 megapixels |

```powershell
curl.exe http://127.0.0.1:8000/lost -F "description=Blue wallet with a scuffed corner" -F "location=Central Library" -F "occurred_at=2026-12-01T10:15:00+05:30" -F "image=@wallet.jpg;type=image/jpeg"
```

A successful request returns HTTP 201 with the submission ID, kind, receipt timestamp, and public item details. For a future UI, use the field names in the 422 response's `detail[].loc` to associate inline error text with the corresponding labeled input. File size and format errors use 413 and 415. Intake returns 503 when no API key is configured and 502 when Gemini fails.

## Run tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The tests mock the Gemini SDK call and use a temporary SQLite database. They cover structured output, both multipart routes, rejected uploads and metadata, persistence, and upstream failures.
