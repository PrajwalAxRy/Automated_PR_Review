# PR Review Assistant

Log in with GitHub, submit a PR URL, and get an AI-generated review you can edit
and post back to the PR. See [PLAN.md](PLAN.md) for the milestone breakdown.

**Status:** All five milestones are implemented — scaffolding, GitHub OAuth,
PR diff + context fetch, Claude review generation, the split-screen UI, and
review tone + posting approved comments back to GitHub.

**Model:** review generation uses **Claude Sonnet 5** — model ID
`claude-sonnet-5` — through the official `anthropic` Python SDK, with structured
outputs (`client.messages.parse`) for schema-validated review JSON.

## Layout

```
server/   FastAPI backend (Python 3.12)
client/   Next.js 16 App Router + Tailwind v4 (TypeScript)
```

## Prerequisites

A GitHub OAuth App (<https://github.com/settings/developers>) configured with:

- **Homepage URL:** `http://localhost:3000`
- **Authorization callback URL:** `http://localhost:8000/auth/github/callback`

## Backend

```bash
cd server
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# create .env (see "Environment variables" below): GITHUB_CLIENT_ID / SECRET / SESSION_SECRET
.venv/bin/uvicorn main:app --reload --port 8000
```

Generate a session secret with:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Tests: `cd server && .venv/bin/python -m pytest`

## Frontend

```bash
cd client
npm install
# create .env.local with NEXT_PUBLIC_API_URL (see "Environment variables" below)
npm run dev                   # http://localhost:3000
```

## Auth design

- `GET /auth/github/login` mints a random `state`, stores it in a short-lived
  encrypted cookie, and redirects to GitHub.
- `GET /auth/github/callback` verifies `state` (constant-time), exchanges the
  code for an access token, and stores that token in the `gh_session` cookie —
  **HTTP-only, SameSite=Lax, encrypted with Fernet** so the raw token is never
  readable from JavaScript or from the cookie value itself.
- `GET /auth/me` proxies GitHub's `/user`; `POST /auth/logout` expires the cookie.

Two local-dev details worth knowing:

- Cookies ignore port, so a cookie set by `localhost:8000` is sent to
  `localhost:3000`. The client's `fetch` calls are cross-**origin** but
  same-**site**, so the `SameSite=Lax` cookie still rides along.
- Deploying the API and client on different registrable domains breaks that
  assumption — you would need `SameSite=None; Secure` (and `COOKIE_SECURE=true`).

## Review pipeline

`POST /pr/analyze` takes `{"pr_url": "...", "tone": "strict"}` and returns PR
metadata, the diff per file, the base-branch source of each changed file, a list
of files skipped for context (with the reason), and the generated review.

- Only `github.com` URLs are accepted, so a crafted host cannot point the server
  at an internal address.
- Context is read at the PR's **base SHA**. Added, removed, binary, oversized,
  and budget-exceeded files are skipped and reported in `skipped_context` rather
  than silently dropped — Claude is told which files it could not see.
- The bulky prompt prefix (system prompt + PR material) is cached and the tone
  instruction sits *after* the cache breakpoint, so switching tone on the same
  PR reuses the prefix instead of paying for it again.
- Tones: `strict` (default), `junior_friendly`, `security_focused`.

`POST /pr/comments` takes `{pr_url, file, line, comment}` and posts one inline
review comment as the authenticated user. The target line is checked against the
diff's hunks first — GitHub only accepts comments on lines shown in the diff, and
rejecting locally gives a usable message instead of an opaque 422.

### Why `REVIEW_*` and not `ANTHROPIC_*`

Model settings are read from `REVIEW_MODEL` / `REVIEW_EFFORT` /
`REVIEW_MAX_TOKENS` / `REVIEW_ANTHROPIC_API_KEY`. Developer machines commonly
export `ANTHROPIC_MODEL` and `ANTHROPIC_API_KEY` for other tooling; inheriting
those silently swapped this app's model out from under it during development.
The SDK still falls back to the standard `ANTHROPIC_API_KEY` when
`REVIEW_ANTHROPIC_API_KEY` is blank.

## Testing

```bash
cd server && .venv/bin/python -m pytest        # 135 tests, no network
```

Live GitHub checks are opt-in and skipped by default:

```bash
GITHUB_INTEGRATION_TOKEN=$(gh auth token) .venv/bin/python -m pytest \
    tests/test_github_integration.py
```

A `conftest.py` fixture hard-blocks the Anthropic client in unit tests — an
ambient `ANTHROPIC_API_KEY` is otherwise enough for an unstubbed test to make a
real, billed model call.

## Verification so far

- `pytest`: 135 passing, 3 skipped (live GitHub). Covers OAuth state/CSRF,
  cookie flags, token-exchange failures, PR URL parsing and SSRF rejection,
  diff/context fetch with every skip rule and cap, GitHub error mapping, prompt
  construction, the Sonnet 5 request shape, retry-on-bad-payload, refusal
  handling, each review tone, diff-hunk line validation, and comment posting.
- Live GitHub integration tests pass against real public PRs.
- `uvicorn` boots with all seven routes; `/healthz` returns `{"status": "ok"}`.
- `npm run build`, `tsc --noEmit`, and `eslint` are clean.
- The file-tree grouping logic was verified against nested, collapsed, and
  root-level paths.
- **Not yet done:** the click-through OAuth flow, a live Claude review, and
  posting a real comment to a real PR. All three need real credentials in
  `server/.env` (a GitHub OAuth App, and an Anthropic key or `ant auth login`
  profile) — see below.

## Trying it end to end

1. Register a GitHub OAuth App with the URLs above and put the client ID and
   secret in `server/.env`, along with a generated `SESSION_SECRET`.
2. Put an Anthropic key in `REVIEW_ANTHROPIC_API_KEY` (or run `ant auth login`).
3. Start both servers, visit <http://localhost:3000>, log in, and paste a PR URL.
4. Use a throwaway PR of your own for the "Approve & Post" step — it writes a
   real comment to GitHub as you.

## Environment variables

The example env files are not included in this copy. Create `server/.env` and
`client/.env.local` by hand with the variables below (all optional unless noted).

**Server (`server/.env`)**

| Variable | Purpose | Default |
|---|---|---|
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | GitHub OAuth App credentials (required) | empty |
| `GITHUB_OAUTH_REDIRECT_URI` | OAuth callback | `http://localhost:8000/auth/github/callback` |
| `GITHUB_OAUTH_SCOPE` | OAuth scope | `repo` |
| `SESSION_SECRET` | Session cookie signing key (random value outside local dev) | insecure dev value |
| `FRONTEND_URL`, `EXTRA_CORS_ORIGINS` | Post-login redirect and extra allowed origins | `http://localhost:3000` |
| `COOKIE_SECURE` | `true` behind TLS | `false` |
| `REVIEW_PROVIDER` | `anthropic` or `openai` | `anthropic` |
| `REVIEW_ANTHROPIC_API_KEY`, `REVIEW_MODEL`, `REVIEW_MAX_TOKENS`, `REVIEW_EFFORT` | Claude settings | `claude-sonnet-5`, `32000`, `high` |
| `REVIEW_BASE_URL`, `REVIEW_SUBSCRIPTION_KEY` | Optional LLM gateway URL and subscription header value | empty |
| `REVIEW_OPENAI_API_KEY`, `REVIEW_OPENAI_MODEL`, `REVIEW_OPENAI_BASE_URL` | OpenAI settings | `gpt-5` |

**Client (`client/.env.local`)**: `NEXT_PUBLIC_API_URL` (for example `http://localhost:8000`).
