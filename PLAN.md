# PR Review Assistant — Milestone Plan

## Context

`pr-review-assistant/` is currently an **empty directory** — this is a greenfield build. The goal is an app where a user logs in with GitHub, submits a PR URL, and gets an AI-generated review (summary, context map, inline risk comments) powered by Claude Sonnet 5 (`claude-sonnet-5`), with the ability to edit and post approved comments back to GitHub as the authenticated user.

The five instruction blocks map cleanly onto five milestones, each of which should be planned, implemented, and tested (backend unit/integration tests + manual frontend verification) before moving to the next, since each milestone's output is a hard dependency for the next (OAuth token → PR fetch → LLM context → UI render → interactive posting).

---

## Milestone 0 — Repo Scaffolding

**Plan:**
- `server/`: FastAPI app skeleton — `main.py`, `routers/`, `services/`, `models/` (Pydantic schemas), `core/config.py` (env-based settings via `pydantic-settings`), `requirements.txt` or `pyproject.toml` (poetry/uv).
- `client/`: `create-next-app` with App Router, TypeScript, Tailwind CSS enabled, `src/app/` structure.
- Root: `.gitignore` (node_modules, __pycache__, .env, .next), `.env.example` for both server/client, top-level `README.md` describing dev setup (skip unless requested — keep minimal).
- Decide session/cookie domain strategy for local dev (e.g. server on :8000, client on :3000, cookie `SameSite=Lax` + CORS with `allow_credentials=True`).

**Test:** `uvicorn main:app --reload` boots and returns 200 on `/healthz`; `npm run dev` boots and renders default Next.js page with Tailwind classes applying.

---

## Milestone 1 — GitHub OAuth + Login Page

**Backend (`server/`):**
- `core/config.py`: `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `GITHUB_OAUTH_REDIRECT_URI`, `SESSION_SECRET`, `FRONTEND_URL` from env.
- `routers/auth.py`:
  - `GET /auth/github/login` — redirects to `https://github.com/login/oauth/authorize` with `client_id`, `redirect_uri`, `scope=repo`, and a signed/random `state` param (store state in a short-lived signed cookie to prevent CSRF).
  - `GET /auth/github/callback` — validates `state`, exchanges `code` for access token via `https://github.com/login/oauth/access_token`, sets the token in an **HTTP-only, Secure (in prod), SameSite=Lax cookie** (e.g. `gh_session`), then redirects to `FRONTEND_URL/dashboard`. Do NOT expose the raw token to JS — consider storing a server-side session id mapped to the token if using in-memory/Redis session store, or store the encrypted token directly in the cookie via `itsdangerous`/`fastapi-sessions` if avoiding a session store.
  - `GET /auth/me` — reads cookie, calls GitHub `/user` API, returns basic profile JSON (used by frontend to check auth state).
  - `POST /auth/logout` — clears cookie.
- `utils/`: token encryption/signing helper if not using a session-store library.

**Frontend (`client/`):**
- `app/login/page.tsx` — "Login with GitHub" button that links/redirects to `${SERVER_URL}/auth/github/login`.
- `app/dashboard/page.tsx` — placeholder page, calls `/auth/me` (via server component fetch with `credentials: include` or a route handler proxy) to confirm session; redirect to `/login` if unauthenticated.
- Middleware or layout-level auth check for protected routes.

**Test:**
- Backend: unit tests mocking GitHub token-exchange HTTP call (httpx mock) verifying state validation, cookie flags (`httponly`, `secure`, `samesite`), and redirect behavior. Test CSRF rejection when `state` mismatches.
- Manual/E2E: click through real GitHub OAuth flow in browser (requires a real GitHub OAuth App registered with callback URL), confirm cookie appears in DevTools as HttpOnly, confirm `/auth/me` returns profile after login, confirm logout clears session.

---

## Milestone 2 — PR Diff Fetch + Context Neighborhood

**Backend:**
- Add `PyGithub` to dependencies.
- `models/schemas.py`: `PRAnalysisRequest { pr_url: str }`, internal dataclasses for `ContextFile { path, content }`.
- `services/github_service.py`:
  - Parse PR URL → `owner, repo, pr_number` (regex on `https://github.com/{owner}/{repo}/pull/{number}`).
  - Auth `Github(auth=Auth.Token(token))` using the token from the session cookie (reuse Milestone 1's cookie-reading dependency).
  - Fetch `pr.get_files()` for the diff/patch per file; capture `filename`, `patch`, `status` (added/modified/removed), `additions/deletions`.
  - For each modified/added file, fetch full source from the **base branch** (`repo.get_contents(path, ref=pr.base.sha)`), decode base64 content — build `context_neighborhood: List[ContextFile]`. Skip removed files and binary files (catch decode errors / check `encoding`).
  - Cap total context size (e.g. max N files / max total bytes) to avoid oversized LLM prompts — log/flag skipped files.
- `routers/pr.py`: `POST /pr/analyze` (Milestone 2 scope: just diff + context fetch, returns raw data) — auth-protected via cookie dependency.

**Test:**
- Unit tests mocking PyGithub (`unittest.mock` or a fixture repo) for: URL parsing edge cases (trailing slash, `.git` suffix, invalid URL → 400), diff parsing for added/modified/deleted files, base-branch content fetch, binary-file skip, size-cap behavior.
- Integration test against a real small public PR (recorded via VCR.py/`responses` cassette, or a manual one-off run) to validate GitHub API assumptions hold.

---

## Milestone 3 — Claude Integration (Structured Review JSON)

**Backend:**
- Add the official `anthropic` Python SDK to dependencies; `ANTHROPIC_API_KEY` in config.
- `services/review_service.py`:
  - Build prompt: PR title/description (via `pr.body`/`pr.title`), unified diff per file, and context neighborhood files — clearly delimited sections (e.g. XML-ish tags) so Claude can distinguish diff vs. full-file context.
  - **Model: `claude-sonnet-5`** (user-specified). Use the exact model ID string — no date suffix.
  - Get structured JSON via the SDK's **structured outputs**, not a forced tool call and not free-text JSON parsing: `client.messages.parse(model="claude-sonnet-5", output_format=ReviewPayload, ...)` returns `response.parsed_output` already validated against the Pydantic model. This replaces the older "submit_review tool + `tool_choice`" workaround.
  - Sonnet 5 specifics: `thinking={"type": "adaptive"}` (`budget_tokens` is removed and returns a 400); tune depth with `output_config={"effort": ...}`; no assistant prefill; 1M context. Stream (`client.messages.stream`) if `max_tokens` gets large.
  - Response schema: `{ summary: str, files_changed_overview: [{path, change_type, description}], review_comments: [{file, line, risk_type, comment}] }`. Retry once on a validation/refusal failure; check `response.stop_reason` before reading content.
  - Cache the stable prefix (system prompt + context neighborhood) with `cache_control` — the same PR gets re-reviewed across tone changes in Milestone 5, so the savings are real. Verify with `usage.cache_read_input_tokens`.
  - Auth: construct a bare `anthropic.Anthropic()` and let it resolve credentials from the environment (`ANTHROPIC_API_KEY`, or an `ant auth login` profile) — never hardcode a key.
- `routers/pr.py`: extend `POST /pr/analyze` to call `review_service` and return the full structured payload (PR metadata + context neighborhood + AI review).

**Test:**
- Unit tests mocking the Anthropic client response to verify prompt construction (contains diff + context + description) and that malformed JSON triggers retry/error path.
- Pydantic schema validation tests (valid/invalid payloads).
- One live smoke test against a real small PR + real API key (manual, not in CI) to sanity-check output quality and latency.

---

## Milestone 4 — Frontend Dashboard (Split-Screen UI)

**Frontend:**
- `app/dashboard/page.tsx` (or a client component within it) — split layout via Tailwind grid/flex (`grid grid-cols-2` or resizable panes).
- **Left pane:**
  - PR URL submission form (`app/components/PRForm.tsx`) — POSTs to server `/pr/analyze` (via a Next.js route handler proxy or direct fetch with credentials).
  - Loading state (LLM calls are slow — show skeleton/spinner).
  - Summary display below the form once results return.
  - "Context Map" tree component (`app/components/ContextMap.tsx`) — renders `files_changed_overview` + context neighborhood as a nested file tree (group by directory path), each node showing change type (added/modified) with an icon/color.
- **Right pane:**
  - `app/components/ReviewCommentCard.tsx` — list of cards from `review_comments`, each showing file:line, a risk-type badge (color-coded: security/style/logic/perf), and comment text.
- Shared types (`types/review.ts`) mirroring backend Pydantic schema — keep in sync manually (or generate via `pydantic` → TS tool, but manual is fine at this scale).

**Test:**
- Manual browser test: submit a known PR, verify split layout renders correctly at desktop widths, verify tree structure matches actual files, verify comment cards show correct data; test loading/error states (invalid URL, network failure, LLM error) render gracefully.
- Basic component tests (if a test setup like Vitest/RTL is added) for tree grouping logic and card rendering given mock data — optional, keep scope light given no existing test infra.

---

## Milestone 5 — Review Tone + Approve & Post to GitHub

**Frontend:**
- Add "Review Tone" `<select>` to `PRForm.tsx` (Strict / Junior-Friendly / Security-Focused), included in the `/pr/analyze` POST body.
- In `ReviewCommentCard.tsx`: add an editable `<textarea>` (pre-filled with AI comment text) and an "Approve & Post" button. On click, POST `{file, line, comment_text}` to a new backend endpoint; show per-card pending/success/error state.

**Backend:**
- `review_service.py`: incorporate `tone` param into the system/user prompt (e.g. tone-specific instructions block) before calling Claude.
- `routers/pr.py`: `POST /pr/comments` (or `/pr/{owner}/{repo}/{pr_number}/comments`) — auth-protected via session cookie; uses PyGithub with the user's token to call `pr.create_review_comment(body, commit_id, path, line)` (matching the diff's head commit SHA, position/line per GitHub's review-comment API — note GitHub requires the comment to anchor to a line within the diff hunk, so validate the target line is part of the PR's changed lines before posting, else return a 400 with a clear message).

**Test:**
- Unit tests: tone parameter changes prompt content (mock Claude call, assert tone string present); posting endpoint mocks PyGithub `create_review_comment` and verifies correct args passed, verifies auth-required (401 without cookie), verifies invalid line/file returns 400.
- Manual E2E: run full flow against a real (throwaway/test) PR — change tone dropdown and confirm different review style, edit a comment, click Approve & Post, confirm comment appears on the actual GitHub PR under the authenticated user.

---

## Cross-Cutting Notes
- **Security:** never log the GitHub token; ensure `Secure` cookie flag in any non-localhost deploy; validate `pr_url` against `github.com` host only (avoid SSRF via crafted hosts); rate-limit `/pr/analyze` given LLM cost.
- **Config:** centralize all secrets (`GITHUB_CLIENT_ID/SECRET`, `ANTHROPIC_API_KEY`, `SESSION_SECRET`) in `server/.env`, never committed.
- **Testing tooling:** `pytest` + `pytest-mock`/`unittest.mock` + `httpx`'s `MockTransport` or `respx` for HTTP mocking on the backend; no frontend test framework unless the user wants one (manual browser verification is sufficient given no existing infra).

## Verification (overall)
After each milestone, run backend tests (`pytest`), start both servers, and manually exercise the milestone's new capability in-browser end-to-end before proceeding — since Milestones 1→5 are strictly dependent (auth token needed for fetch, fetch needed for LLM context, LLM output needed for UI, UI needed for edit/post).
