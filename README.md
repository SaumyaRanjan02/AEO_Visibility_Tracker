# AEO Visibility Tracker

Multi-tenant web app that measures how often AI assistants (ChatGPT, Perplexity, Claude, Gemini)
mention a brand when buyers ask real questions. **Bring your own key:** each workspace pastes its
own provider API keys in Settings, and every AI call is billed to that workspace's provider account.

## How it works

1. **Collect.** Each active prompt is asked on every selected platform, N times, with web search on.
   Every answer and its citations are saved verbatim in `raw_answers`.
2. **Extract.** A cheap "reader" model turns each answer into strict JSON (brands in order,
   recommended, sentiment, claims). Deterministic code then does the parts that have exact answers:
   - Merges aliases into the brand.
   - Reduces URLs to domains.
   - Detects your own domain.
   - Runs a plain-text check that catches the brand when the LLM missed it.
3. **Score.** Writes these to `weekly_metrics`, per platform and overall:
   - Mention rate.
   - Unprompted mention rate.
   - Average position.
   - Recommendation rate.
   - Share of voice.
   - Citation share.
   - Gap prompts.
   - A breakdown by intent.

   It also adds an alert when the unprompted rate moves by more than the threshold.

Runs are **idempotent and resumable**. Each prompt/platform/sample slot is unique, so a crashed or
re-queued run skips work that's already done.

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env          # then fill in AEO_SECRET_KEY and AEO_ENCRYPTION_KEYS (commands are in the file)
# set AEO_MOCK_PROVIDERS=true to try it without any provider keys
uvicorn app.main:app --port 8000
```

Open http://localhost:8000. Create a workspace, then:
- In **Settings**, add keys, pick platforms and a reader model.
- In **Prompts**, import `samples/prompts_dhampur_green.csv`.
- In **Runs**, start a run.

Run the tests with `pytest -q`. They need no network, because provider responses are mocked.

## Security model

| Concern | Implementation |
|---|---|
| Tenant isolation | Every tenant table carries `tenant_id`. Routes scope through `Ctx.tenant_id` only, and foreign rows return 404. Covered by `tests/test_security.py`. |
| BYOK secrets | AES-256-GCM, with the AAD bound to (tenant, provider). Only ciphertext and last 4 characters are stored, and keys are never returned or logged. Provider error messages are scrubbed of the key. |
| No hardcoded secrets | Secret key, encryption keys and provider API endpoints come only from `.env`, which is git-ignored. The app refuses to start if any is missing or weak, and a test fails if a secret or endpoint appears in `app/`. |
| Key rotation | `AEO_ENCRYPTION_KEYS="v2:...,v1:..."`. The first key encrypts and all of them decrypt. |
| Key validation | Each key is checked against the provider on save, and can be re-tested from the UI. |
| Auth | Argon2 password hashes. Signed session JWT in an HttpOnly SameSite=Lax cookie. Logout revokes all sessions through `session_version`. Lockout after repeated failures. Rate-limited login and registration. |
| CSRF | Double-submit token (cookie plus `X-CSRF-Token` header) on every state-changing request. |
| XSS | Strict CSP with no inline script or style. The UI builds the DOM with `textContent` only. |
| Roles | Owner and admin can manage keys, settings, prompts and runs. Members are read-only. |
| Cost guard | Per-tenant `max_calls_per_run` plus a global ceiling. One active run per tenant. A provider that returns an auth error is dropped for the rest of the run. |
| Prompt injection | Answers are passed to the reader as delimited untrusted data. Output is schema-validated, and target detection is double-checked deterministically. |

## Production checklist

Production mode (`AEO_ENV=production`) refuses to start without `AEO_SECRET_KEY`,
`AEO_ENCRYPTION_KEYS` and `AEO_COOKIE_SECURE=true`.

**Already handled**
- Fail-fast config check for production.
- Security headers, including HSTS when cookies are secure.

**To do before go-live**
- **Database:** use Postgres (`AEO_DATABASE_URL=postgresql+psycopg://...`). Add Alembic migrations
  before the first schema change, since tables are currently created with `create_all`.
- **Workers:** run web with `AEO_RUN_WORKER=false` behind TLS, plus one or more `python -m app.worker`
  processes. Claiming runs is atomic, so several workers are safe.
- **Rate limiting:** the in-process limiter doesn't work across multiple web instances. Replace it
  with a Redis-backed one.
- **Key management:** store the encryption keys in a KMS or secret manager, not in a file.
- **Account features:** add password reset by email, email verification, and optionally SSO.
  None of these are built yet.
- **Python version:** use Python 3.11+ (the code supports 3.9 and up).
