<div align="center">

# Smart_insurance_claims_automation<br>(SICA)

**From a photo of a claim form to an approved claim, with a person in charge of every decision.**

![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-workflow-1C3C3C?logo=langchain&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![SQLite | PostgreSQL](https://img.shields.io/badge/SQLite%20%7C%20PostgreSQL-4169E1?logo=postgresql&logoColor=white)

[Features](#features) · [Screenshots](#screenshots) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Before real use](#before-real-use)

</div>

A motor insurance claims application. It takes in claim documents and photos, reads them, lets a verifier check
what was read, applies versioned rules, sends the claim to the right approver and records every action. It was
built from a business requirements document and a set of wireframes.

## Features

| | |
|---|---|
| **Document reading** | PDF, Word, scans and phone photos, read on your own computer, including sideways shots |
| **Human verification** | Each field shows its source document and confidence; weak or missing ones are flagged |
| **Claim checks** | Policy cover, duplicates, reused files and mismatched vehicle numbers |
| **Rules, not guesses** | Money, coverage and routing come from versioned rules, never from a language model |
| **Approval routing** | Managers, claims assessors and delegated approvals |
| **Audit trail** | A hash-chained activity log with search, filters and export |
| **Security** | Role-based access, two-step sign-in, single sign-on (OpenID Connect), encrypted file storage |
| **Administration** | Rule versions, users, policy register, password reset and data retention |

## Screenshots

| Verify the fields against the document | Approve what needs a manager |
|---|---|
| ![Verification screen](docs/screenshots/verification.jpg) | ![Approval queue](docs/screenshots/approvals.jpg) |
| **Dashboard** | **Sign in** |
| ![Claims dashboard](docs/screenshots/dashboard.jpg) | ![Sign-in page](docs/screenshots/sign-in.jpg) |

All people, policies and documents shown are invented sample data.

## Quick start

You need **Python 3.12+** and **Node 22+**.

```powershell
git clone https://github.com/NeuralArjun/Smart_Insurance_Claims_Automation_SICA.git
cd Smart_Insurance_Claims_Automation_SICA
python run.py
```

`run.py` installs what is missing, builds the web app, starts the server and opens http://localhost:8000.
Press Ctrl+C to stop. Set `PORT` to use another port.

### Try a claim

Demo mode is on by default and only accepts connections from your own computer. The sign-in page has a
one-click account for each role.

1. **Field employee:** create a claim, add the files in `samples/`, then submit. `samples/photos/` holds photo
   versions for a claim by Fatima Sheikh, policy `POL-446018`, vehicle `KL11 FS 08`, incident 24 Dec 2026.
2. **Verifier:** open the claim, settle the highlighted fields and submit for approval. `CLM-000318` is ready
   to check.
3. **Manager:** review and decide claims above 10,000.
4. **Claims assessor:** handle specialist reviews and delegated approvals.
5. **Head of Claims:** see the activity log and dashboard.
6. **Administrator:** manage rules, users, policies and retention.

Email sign-in also works (`<first>.<last>@example.com`). The demo password is set in `backend/app/seed.py` and
can be overridden with `CLAIMS_DEMO_PASSWORD`. To start over, stop the server and delete `backend/data`.

## How it works

```mermaid
flowchart LR
    A[Capture documents] --> B[Read and classify]
    B --> C{{Verifier checks fields}}
    C --> D[Rule and duplicate checks]
    D -->|failed or uncertain| E{{Claims assessor}}
    D -->|above threshold| F{{Manager}}
    D -->|within threshold| G{{Delegated approval}}
```

| Part | Where |
|---|---|
| Workflow with pauses for people (LangGraph, checkpointed) | `backend/app/agents/graph.py` |
| Tools the workflow calls (LangChain), each call logged | `backend/app/agents/tools.py` |
| Rules, amounts, duplicates, routing (deterministic) | `backend/app/services/` |
| API under `/api/v1` | `backend/app/api/` |
| Screens (React, TypeScript) | `frontend/src/` |

## Reading documents

- PDF and Word files with text are read directly.
- Scans and photos are read on your computer by [RapidOCR](https://github.com/RapidAI/RapidOCR), so no image
  leaves the machine. Printed text works; handwriting is not reliable. Without RapidOCR the app uses
  [Tesseract](https://github.com/tesseract-ocr/tesseract) if it is on `PATH`.
- **Claude vision is optional and off by default.** Turning it on sends document images to the Claude API
  (`claude-opus-5-6`, which requires 30-day data retention, with server-side refusal fallbacks).

  ```powershell
  ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
  ```

  With a key in `ANTHROPIC_API_KEY` it switches on by itself; after `ant auth login`, also set
  `CLAIMS_USE_LLM=1`. If Claude Code says its own `/login` is expiring or has ended, run `/login` before going
  on, or it can switch to this sign-in without asking, which sends the conversation to your Console organization
  and bills it. When it is on, Claude also writes the claim summary from incident facts and check results only,
  without names or identity numbers.

## Configuration

<details>
<summary><b>Sign-in</b></summary>

Anyone can turn on two-step sign-in (authenticator app) under **Security**; an administrator can reset it.

Company single sign-on appears when `CLAIMS_OIDC_ISSUER`, `CLAIMS_OIDC_CLIENT_ID`, `CLAIMS_OIDC_CLIENT_SECRET`
and `CLAIMS_OIDC_REDIRECT_URI` (ending `/api/v1/auth/sso/callback`) are set. It only admits people who already
have an active account with the same verified email, and leaves the second factor to your provider.
</details>

<details>
<summary><b>Processing queue</b></summary>

Document processing is queued in the database and retried up to three times. The server runs its own worker. To
run it separately, start the server with `CLAIMS_WORKER=0` and run `python -m app.worker` from `backend`.
</details>

<details>
<summary><b>Manual setup and front-end development</b></summary>

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python -m pip install -r backend\requirements.txt
npm --prefix frontend install
npm --prefix frontend run build
backend\.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --port 8000
```

For front-end work, also run `npm --prefix frontend run dev`; it proxies `/api` to port 8000.
</details>

<details>
<summary><b>Docker</b></summary>

Copy `.env.example` to `.env`, fill in the values it describes, then run `docker compose up --build`. The image
and the PostgreSQL setup have **not been built or tested yet**.
</details>

## Tests

```powershell
backend\.venv\Scripts\python -m pytest -q backend
```

## Before real use

Set `CLAIMS_DEMO_MODE=0` (then `CLAIMS_ADMIN_EMAIL` and `CLAIMS_ADMIN_PASSWORD` are required), supply
`CLAIMS_TOKEN_SECRET` and `CLAIMS_STORAGE_KEY` from a secret manager, and serve over HTTPS.

Known limits:

- Policies are records in the local database, not a connection to a live policy system.
- Files are encrypted on local disk; there is no S3-style object storage or vector search.
- Single sign-on has only been tested against a simulated provider.
- Malware scanning is basic unless `CLAMAV_HOST` points to a ClamAV server.
- The activity log blocks edits, but someone with direct database access could rewrite it.
- People cannot reset their own password; an administrator does it.
- There are no full database migrations, no general API rate limiting (only sign-in is limited) and no
  multi-server workflow store.
- Retention keeps the claim register and the activity log, which can include typed reasons.
