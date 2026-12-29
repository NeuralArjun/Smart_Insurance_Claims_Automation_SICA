# Insurance claims automation

Motor claim intake, document reading, human verification, rule checks, approval and a full activity log,
built from the business requirements document and the claims automation wireframes.

## Run it (Windows PowerShell)

Needs Python 3.12+ and Node 22+. One command does the setup, starts the server and opens the browser:

```powershell
python run.py
```

Press Ctrl+C to stop. Set `PORT` to use another port. The steps below do the same by hand.

First time only:

```powershell
python -m venv backend\.venv
```
```powershell
backend\.venv\Scripts\python -m pip install -r backend\requirements.txt
```
```powershell
npm --prefix frontend install
```
```powershell
npm --prefix frontend run build
```

Start the server, then open http://127.0.0.1:8000

```powershell
backend\.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --port 8000
```

For front-end development, also run `npm --prefix frontend run dev` (it proxies `/api` to port 8000).

## Try it

Demo mode is on by default and only accepts connections from your own computer. The sign-in page has one-click accounts for each role. Email sign-in also works
(`<first>.<last>@example.com`); the demo password is set in `backend/app/seed.py` and can be overridden
with `CLAIMS_DEMO_PASSWORD`.

1. **Field employee**: New claim, then add the five files in `samples/`, then Submit. A wrong file can be
   removed until the claim is submitted.
2. **Verifier**: open a claim, settle the highlighted fields, Submit for approval. `CLM-000318` is ready to check.
3. **Manager**: Approvals, then Review. Claims above 10,000 arrive here.
4. **Claims assessor**: specialist review (failed or uncertain checks) and delegated approvals.
5. **Head of Claims**: Activity log (search, filter, export) and Dashboard.
6. **Administrator**: publish new rule versions (threshold, required documents, extra document types,
   which checks go to a specialist, waiting-time limit, retention period), manage users and delete data that
   is past retention. A **Manager** or **Head of Claims** closes a decided claim first. The administrator also
   keeps the policy register and can reset another person's password, which signs them out.

To start over, stop the server and delete `backend/data`.

## How it works

| Part | Where |
|---|---|
| Workflow with pauses for people (LangGraph, checkpointed) | `backend/app/agents/graph.py` |
| Tools the workflow calls (LangChain), each call logged | `backend/app/agents/tools.py` |
| Rules, amounts, duplicates, routing (deterministic) | `backend/app/services/` |
| API under `/api/v1` | `backend/app/api/` |
| Screens (React, TypeScript) | `frontend/src/` |

Money, coverage and routing are decided by versioned rules, never by a language model.

## Reading documents

- PDF and Word files with text are read directly, with no extra software.
- Scans and photos are read on your computer by [RapidOCR](https://github.com/RapidAI/RapidOCR), whose models
  come with the package, so no image leaves the machine. Printed text works; handwriting is not reliable.
  A field keeps the score of the line it was read from, and weak ones are flagged for the verifier.
  Without RapidOCR the app uses [Tesseract](https://github.com/tesseract-ocr/tesseract) if it is on `PATH`.
- **Claude vision is off by default.** Turning it on sends document images to the Claude API.
  It uses `claude-opus-5-6` (requires 30-day data retention) with server-side refusal fallbacks enabled.

  ```powershell
  ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
  ```

  With a key in `ANTHROPIC_API_KEY` it switches on by itself; after `ant auth login`, also set `CLAIMS_USE_LLM=1`.
  If Claude Code says its own `/login` is expiring or has ended, run `/login` before going on, or it can switch
  to this sign-in without asking, which sends the conversation to your Console organization and bills it.

The claim summary is also written by Claude when this is on; only incident facts and check results are sent,
not names or identity numbers. Token use and an estimated cost appear on the dashboard.

## Sign-in

Anyone can turn on two-step sign-in (authenticator app) under **Security**. An administrator can reset it.

Company single sign-on (OpenID Connect) appears when `CLAIMS_OIDC_ISSUER`, `CLAIMS_OIDC_CLIENT_ID`,
`CLAIMS_OIDC_CLIENT_SECRET` and `CLAIMS_OIDC_REDIRECT_URI` (ending `/api/v1/auth/sso/callback`) are set.
It only admits people who already have an active account with the same verified email, and leaves the
second factor to your provider.

## Processing queue

Document processing is queued in the database and retried up to three times. The server runs its own worker.
To run it separately, start the server with `CLAIMS_WORKER=0` and run `python -m app.worker` from `backend`.

## Tests

```powershell
backend\.venv\Scripts\python -m pytest -q backend
```

## Docker

Copy `.env.example` to `.env`, fill in the values it describes, then run `docker compose up --build`.
The image and the PostgreSQL setup have not been built or tested yet.

## Before real use

Set `CLAIMS_DEMO_MODE=0` (then `CLAIMS_ADMIN_EMAIL` and `CLAIMS_ADMIN_PASSWORD` are required), supply
`CLAIMS_TOKEN_SECRET` and `CLAIMS_STORAGE_KEY` from a secret manager, and serve over HTTPS.

Not built yet, although the requirements document mentions or implies it:

- A live policy system: policies are sample records in the local database.
- S3-style object storage (files are encrypted on local disk) and vector search.
- Single sign-on has only been tested against a simulated provider.
- Malware scanning beyond basic checks, unless `CLAMAV_HOST` points to a ClamAV server.
- A tamper-proof audit store: the log is hash-chained and blocks edits, but someone with direct database
  access could rewrite it. Keep database access restricted.
- Password reset, and ending a session early (a token lasts 8 hours unless the account is disabled).
- Full database migrations (new columns are added at start-up; nothing else is changed), general API rate
  limiting (only sign-in is limited) and a multi-server workflow store.
- Retention keeps the claim register and the activity log, which can include typed reasons. Backups you made
  yourself, such as `backend/data/backup-before-gaps`, are not touched.
