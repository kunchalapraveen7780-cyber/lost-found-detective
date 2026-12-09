# Lost & Found Detective

Author: Kunchala Praveen Kumar

- **Live demo:** <https://lost-found-detective-rho.vercel.app/> (Vercel). `GET /health` shows which storage is active: `shared-libsql` means every serverless instance shares one database; `instance-local-sqlite` means each instance has its own temporary SQLite file, so a browser session can disappear if Vercel routes a later request to a different instance.
- Single-container deployment to Google Cloud Run: [docs/DEPLOY.md](docs/DEPLOY.md)
- [Public GitHub repository](https://github.com/kunchalapraveen7780-cyber/lost-found-detective.git)

Lost property reports are hard to compare across incomplete descriptions, similar-looking items, and different locations. This app accepts reports with photos, finds and explains plausible matches, asks the claimant about private ownership details, and coordinates pickup with an expiring code.

## Local setup

Use Python 3.12 with an up-to-date pip installer. The sample gallery works on a fresh checkout. For real submissions, copy [.env.example](.env.example) to `.env` and set `GEMINI_API_KEY`. Set `MAPS_BROWSER_KEY` to enable the map picker. With the Maps key omitted, the browser accepts latitude and longitude directly. [Google AI Studio API keys](https://aistudio.google.com/api-keys) · [Maps key restrictions](https://developers.google.com/maps/api-security-best-practices)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Open the browser UI and submit a report. Keep that tab open for its matches and pickup. For a two-party walkthrough, use a separate browser profile or private window for the finder. The first report in each session creates a local account and returns its bearer credential once. The browser keeps that credential in tab-scoped session storage. API clients can also create an account with `POST /identity` and send the credential in `Authorization: Bearer <token>`. [Local app](http://127.0.0.1:8000/) · [OpenAPI docs](http://127.0.0.1:8000/docs)

Startup creates the SQLite database and the `private` and `public` upload directories under `UPLOADS_PATH`, or under `uploads/` next to the database by default. SQLite stores the submitted images. With `SEED_ON_START=true` (the default), startup installs 24 synthetic reports and generates their images locally. Sample records are excluded from live candidate matching. Set `SEED_ON_START=false` to disable the sample gallery and future startup seeding. `GET /health` checks database readiness. [Sample matches](http://127.0.0.1:8000/demo)

## How the requirements map to the code

| Requirement | Implemented? | File and function | Covering test |
| --- | --- | --- | --- |
| Image analysis | Yes | [app/agents/intake.py](app/agents/intake.py) · `IntakeAgent._generate` | [test_agent_sends_image_description_and_schema](tests/test_intake.py) |
| Description use | Yes | [app/agents/intake.py](app/agents/intake.py) · `IntakeAgent.analyze` | [test_agent_sends_image_description_and_schema](tests/test_intake.py) |
| Timestamp filtering | Yes | [app/agents/matching.py](app/agents/matching.py) · `filter_candidate` | [test_filter_and_score](tests/test_matching.py) |
| Location and distance | Yes | [app/agents/matching.py](app/agents/matching.py) · `haversine` | [test_filter_and_score](tests/test_matching.py) |
| Automatic matching | Yes | [app/routes/submissions.py](app/routes/submissions.py) · `_submit` | [test_new_found_item_matches_in_background](tests/test_matching.py) |
| Explainable match reason | Yes | [app/agents/matching.py](app/agents/matching.py) · `scored_match` | [test_filter_and_score](tests/test_matching.py) |
| Ownership questions | Yes | [app/agents/verification.py](app/agents/verification.py) · `VerificationAgent.start` | [test_verification_pass_and_question_cache](tests/test_verification.py) |
| Private answer checking | Yes | [app/agents/verification.py](app/agents/verification.py) · `VerificationAgent.answer` | [test_three_failures_lock_claimant](tests/test_verification.py) |
| User notification | Yes | [app/agents/notification.py](app/agents/notification.py) · `NotificationAgent.notify` | [test_pickup_hash_expiry_and_recovery](tests/test_verification.py) |
| Recovery confirmation | Yes | [app/handover_store.py](app/handover_store.py) · `HandoverStore.confirm` | [test_pickup_hash_expiry_and_recovery](tests/test_verification.py) |
| Visible agent workflow | Yes | [app/orchestrator.py](app/orchestrator.py) · `Orchestrator.step` | [test_submission_records_activity](tests/test_activity.py) |
| Resilient intake | Yes | [app/agents/intake.py](app/agents/intake.py) · `IntakeAgent._generate`, `fallback_analysis` | [test_transient_failures_are_retried_then_succeed](tests/test_intake.py), [test_provider_failure_saves_description_only_report](tests/test_submissions.py) |
| Clear upload limit | Yes | [app/limits.py](app/limits.py) · `JSONBodyLimitMiddleware`; `detective.js` · `reportPage` | [test_upload_size_limit](tests/test_submissions.py) |

```mermaid
flowchart LR
    A[Lost or found report] --> B[Intake agent]
    B --> C[Privacy shield for found photos]
    C --> D[(SQLite)]
    D --> E[Matching agent]
    E --> F[Match notification]
    E --> G[Verification agent]
    G -->|Verified| H[Handover agent]
    H --> I[Pickup and Google Calendar]
    I --> J[Finder redeems code]
    J --> K[Item returned notification]
    B -. Gemini unavailable after 2 retries .-> M[Description-only fallback]
    M --> D
    B & C & E & G & H --> L[Sanitized activity log]
```

### Main API flow

1. `POST /lost` or `POST /found` with multipart fields `description`, `location`, `occurred_at`, `image`, `latitude`, and `longitude`. For example, use `2026-12-01T10:15:00+05:30` for a timezone-aware timestamp.
2. After background processing, call `GET /lost/{id}/matches` as the lost report owner. Matching only considers items within the configured category, time, and distance limits. A new report prompts one Gemini batch over uncached candidates. Intake and pair judgments are cached in SQLite.
3. Call `POST /matches/{id}/verify/start`, then submit exactly three answers to `POST /matches/{id}/verify/answer`. The response provides a generic pass or fail.
4. After a passing claim, call `GET /matches/{id}/handover` or follow its notification. The owner issues a code with `POST /handover/{id}/code` and shows it to the finder. The finder submits it to `POST /handover/{id}/confirm`.
5. Read account messages at `GET /notifications`. Use `GET /activity` or `GET /activity/{item_id}` for sanitized workflow history.

## Google services

| Service | What it does here | File · function | On the live Vercel demo |
| --- | --- | --- | --- |
| Gemini API | Extracts item attributes and private photo regions | `app/agents/intake.py` · `IntakeAgent._generate` | Yes |
| Gemini API | Ranks shortlisted lost/found pairs | `app/agents/matching.py` · `MatchingAgent.run` | Yes |
| Gemini API | Picks ownership question topics and judges answers | `app/agents/verification.py` · `VerificationAgent.start`, `VerificationAgent.answer` | Yes |
| Maps JavaScript API | Location picker and lost/found comparison map | `app/web/static/maps.js` · `initPicker`, `comparisonMap` | Only when `MAPS_BROWSER_KEY` is set; otherwise labelled latitude/longitude inputs and a text comparison are used |
| Google Calendar | Prefilled "add pickup" event link, no OAuth | `app/agents/handover.py` · `calendar_url` | Yes |
| Cloud Run | Runs the non-root container on one warm instance so every request shares one SQLite database | `Dockerfile` (`CMD` starts `app.main:app` on `$PORT`); command in [docs/DEPLOY.md](docs/DEPLOY.md) | No — documented deployment path, not the live demo |
| Secret Manager | Injects `GEMINI_API_KEY` and `HANDOVER_OTP_SECRET` on Cloud Run | `--set-secrets` in [docs/DEPLOY.md](docs/DEPLOY.md); read by `app/config.py` · `Settings` | No — Vercel uses project environment variables |
| Gmail SMTP (optional) | Mirrors generic notifications by email | `app/agents/notification.py` · `SMTPChannel.deliver` | Not configured; the in-app inbox is used |

All Gemini calls go through `app/agents/gemini.py` · `generate_json` and `with_retries` (two retries with short backoff for timeouts, 429 and 5xx).

[Gemini models](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite) · [Maps JavaScript API](https://developers.google.com/maps/documentation/javascript/load-maps-js-api) · [Cloud Run secrets](https://docs.cloud.google.com/run/docs/configuring/services/secrets)

If Gemini still fails after two retries, a report is not rejected. It is saved with a category and colour inferred from the description, its found photo stays withheld from the public view, and the activity log shows "Intake degraded". The intake receipt reports `"analysis": "description-only"`. Because a description-only found report has no photo-derived private clues, ownership verification for it answers 409 "unavailable" rather than guessing. The finder can submit the report again once Gemini recovers.

Shared storage for serverless hosts: setting `TURSO_DATABASE_URL` (a `libsql://` URL), `TURSO_AUTH_TOKEN` and `HANDOVER_OTP_SECRET` (at least 32 random characters) switches storage to one shared libSQL database (`app/shared_db.py` · `SharedConnection`), and `/health` then reports `"storage":"shared-libsql"`. This is required for reliable sessions on Vercel. Cloud Run with one instance does not need it.

## Tests and demo

```powershell
.\.venv\Scripts\python.exe -m ruff check app tests scripts
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing --cov-fail-under=85
.\.venv\Scripts\python.exe -m scripts.run_demo
```

The tests mock all Gemini calls. The offline demo seeds 24 synthetic reports, runs background matching, submits a fake and a genuine claim, and redeems a pickup code. It writes sample API responses to [demo_output/demo.json](demo_output/demo.json). The seed command, `python -m scripts.seed`, creates a fresh SQLite file and a manifest of item IDs. Demo files omit raw account tokens, ownership clues, claimant answers, and pickup codes.

`scripts/browser_audit.py` drives the whole flow in Chromium at 1280 px and 390 px against a running server: lost and found reports, match, ownership questions, pickup code, wrong code, correct code. It runs axe-core on all eight pages and on every intermediate state, submits `<script>alert(1)</script>` and `<img src=x onerror=alert(1)>` as description and location, and fails on any JavaScript dialog or injected element. It also checks the 5 MB photo message and that every report field is found by its label. Install it with `pip install playwright axe-playwright-python` and `python -m playwright install chromium`, then run `python -m scripts.browser_audit <base-url>`. On a local server with Gemini mocked it reported 58 checks passed and zero axe violations.

Run `python -m scripts.evaluate` for deterministic mock metrics or `python -m scripts.evaluate --live` to send the synthetic inputs to Gemini. Outputs are [evaluation.md](demo_output/evaluation.md) and [evaluation.json](demo_output/evaluation.json). The measured mock run used the default settings.

| Metric | Offline result |
| --- | ---: |
| Top-1 match accuracy, including correctly unmatched reports | 12/12 |
| False-match rate among returned pairs | 0/8 |
| Fake-claimer rejection on correctly matched pairs | 8/8 |
| Completed pickups | 8/8 |

## Security and limitations

- Configuration comes from the process environment or the ignored `.env`. Request parsing validates size, file type, timestamp, coordinates, and field limits. SQLite queries use parameters. The API returns field errors or a generic server error.
- The public photo route uses a separately encoded copy and withholds it when Gemini reports uncertainty or omits the region data. Privacy detection and semantic judgment are probabilistic. Human review is appropriate for sensitive data and disputed claims in a production system.
- Candidate explanations use a fixed vocabulary and measured distance and time. Ownership questions use approved templates. Activity, notifications, and answer responses omit clues and answers. Verification requires sufficient private evidence and limits each claimant to three attempts by default. Known duplicate clues are removed from intake receipts.
- Bearer credentials are high-entropy tokens stored as digests. Tab-scoped browser accounts have no account recovery. The submission and identity routes have peer-based limits, and verification and pickup are limited per account. OTPs are keyed hashes with an expiry and an attempt cap. Reissuing a code invalidates the previous one. A stable `HANDOVER_OTP_SECRET` preserves code validity across process restarts that retain the database.
- API submissions without coordinates are accepted for compatibility and excluded from distance matching. Matches are capped per incoming item. Matching runs in process, with one ranking batch for a new found item across its shortlisted lost reports or for a new lost report across its shortlisted found items. Failed background runs appear in the activity log.
- Pickup chooses the first available configured location and time block. The demo assumes its locations are staffed during those slots.
- On Vercel without the Turso variables, each serverless instance has its own temporary SQLite file, so accounts, reports and pickups are not shared between instances and a session can return 401 a few seconds after it was created. With the Turso variables set, all instances share one database. The Cloud Run path instead runs exactly one instance (`--min-instances=1 --max-instances=1`), which caps throughput at one container and keeps data only for that instance's lifetime. Firestore adapters, private Cloud Storage, a durable job queue, verified accounts, and staffed calendars are production extensions.
- The mock score describes only the supplied synthetic cases and deterministic word-based judge. Live Gemini quality and configured Maps and SMTP require separate validation.
