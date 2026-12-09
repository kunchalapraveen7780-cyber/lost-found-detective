# Lost & Found Detective

Author: Kunchala Praveen Kumar

- [Live Vercel demo](https://lost-found-detective-rho.vercel.app/)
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
    B & C & E & G & H --> L[Sanitized activity log]
```

### Main API flow

1. `POST /lost` or `POST /found` with multipart fields `description`, `location`, `occurred_at`, `image`, `latitude`, and `longitude`. For example, use `2026-12-01T10:15:00+05:30` for a timezone-aware timestamp.
2. After background processing, call `GET /lost/{id}/matches` as the lost report owner. Matching only considers items within the configured category, time, and distance limits. A new report prompts one Gemini batch over uncached candidates. Intake and pair judgments are cached in SQLite.
3. Call `POST /matches/{id}/verify/start`, then submit exactly three answers to `POST /matches/{id}/verify/answer`. The response provides a generic pass or fail.
4. After a passing claim, call `GET /matches/{id}/handover` or follow its notification. The owner issues a code with `POST /handover/{id}/code` and shows it to the finder. The finder submits it to `POST /handover/{id}/confirm`.
5. Read account messages at `GET /notifications`. Use `GET /activity` or `GET /activity/{item_id}` for sanitized workflow history.

## Google services

- **Gemini API** classifies the item, identifies private image regions, ranks shortlisted pairs, selects ownership question topics, and judges claimant answers. [Gemini model reference](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite)
- **Maps JavaScript API** sets report locations and compares lost and found coordinates. The HTML always offers labeled coordinate inputs and a textual comparison. [Google Maps JavaScript API](https://developers.google.com/maps/documentation/javascript/load-maps-js-api)
- **Google Calendar** opens a prefilled, user-confirmed pickup event with the reserved location and time. This flow uses a template link and requires no Calendar OAuth setup.
- **Gmail SMTP** can mirror generic notifications when credentials and a recipient mapping are configured. The in-app inbox works independently.
- **Cloud Run** can run the non-root container on its assigned port. [Deployment instructions](docs/DEPLOY.md)

| Service | Implementation entry point |
| --- | --- |
| Gemini | `app/agents/intake.py` — `IntakeAgent._generate` |
| Maps JavaScript API | `app/web/static/maps.js` — `initPicker` and `comparisonMap` |
| Google Calendar | `app/agents/handover.py` — `calendar_url` builds a prefilled event link |
| Gmail SMTP (optional) | `app/agents/notification.py` — `SMTPChannel.deliver` |
| Cloud Run | `Dockerfile` starts `app.main:app`; deployment command in `docs/DEPLOY.md` |
| Secret Manager | `docs/DEPLOY.md` binds secret versions at deploy time; `app/config.py` — `Settings` reads the injected environment |

For shared storage on Vercel, create a Turso libSQL database. In the project’s Production environment set `TURSO_DATABASE_URL` (libsql:// hostname), `TURSO_AUTH_TOKEN` (read/write), and `HANDOVER_OTP_SECRET` (a stable random secret of at least 32 characters). Redeploy. Check `/health` for `"storage":"shared-libsql"`. Every instance reads and writes the same primary database, including session digests, photos, notifications and pickup records. Start a new browser session after switching databases. Reports in an earlier instance’s temporary SQLite file are not migrated. Without Turso the demo uses instance-local SQLite.

## Tests and demo

```powershell
.\.venv\Scripts\python.exe -m ruff check app tests scripts
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing --cov-fail-under=85
.\.venv\Scripts\python.exe -m scripts.run_demo
```

The tests mock all Gemini calls. The offline demo seeds 24 synthetic reports, runs background matching, submits a fake and a genuine claim, and redeems a pickup code. It writes sample API responses to [demo_output/demo.json](demo_output/demo.json). The seed command, `python -m scripts.seed`, creates a fresh SQLite file and a manifest of item IDs. Demo files omit raw account tokens, ownership clues, claimant answers, and pickup codes.

A Chrome check exercised reporting through finder confirmation with Gemini mocked. Axe reported zero automated WCAG 2.1 A/AA violations across nine checked states spanning all eight application pages, including the sample gallery at 320 px. A subsequent scan checked all eight pages at both 1280 px and 320 px with zero axe violations. The final QA run passed 54 tests with 96.69% statement coverage of app/. Ruff passed.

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
- Pickup chooses the first available configured location and time block. The demo assumes its locations are staffed during those slots. Cloud Run SQLite data lasts for the instance lifetime. Firestore adapters, private Cloud Storage, a durable job queue, verified accounts, and staffed calendars are production extensions.
- The mock score describes only the supplied synthetic cases and deterministic word-based judge. Live Gemini quality, configured Maps and SMTP, and a deployed Cloud Run instance require separate validation.
