/**
 * Captures demo screenshots of the app into ../screenshots/.
 *
 * The backend is not called: every http://localhost:8001 request is fulfilled
 * from the fixtures below, so the shots are deterministic and need no GitHub
 * session. Run with the Next dev server up: `npm run dev` then `node scripts/screenshots.mjs`.
 */
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "playwright";

const BASE = "http://localhost:3001";
const OUT = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
  "..",
  "screenshots",
);

const USER = {
  login: "demo-user",
  name: "Demo User",
  avatar_url: "https://avatars.githubusercontent.com/u/9919",
};

const ANALYSIS = {
  pr: {
    owner: "acme",
    repo: "payments-api",
    number: 482,
    title: "Add refund endpoint and idempotency keys",
    body: null,
    author: "dana-w",
    state: "open",
    draft: false,
    html_url: "https://github.com/acme/payments-api/pull/482",
    base_ref: "main",
    base_sha: "a1b2c3d",
    head_sha: "e4f5g6h",
  },
  files: [
    {
      path: "app/api/refunds.py",
      change_type: "added",
      additions: 96,
      deletions: 0,
      changes: 96,
      previous_path: null,
      patch: null,
    },
    {
      path: "app/services/payments.py",
      change_type: "modified",
      additions: 41,
      deletions: 12,
      changes: 53,
      previous_path: null,
      patch: null,
    },
    {
      path: "app/db/models.py",
      change_type: "modified",
      additions: 18,
      deletions: 2,
      changes: 20,
      previous_path: null,
      patch: null,
    },
    {
      path: "tests/test_refunds.py",
      change_type: "added",
      additions: 74,
      deletions: 0,
      changes: 74,
      previous_path: null,
      patch: null,
    },
    {
      path: "docs/api/refunds.md",
      change_type: "added",
      additions: 22,
      deletions: 0,
      changes: 22,
      previous_path: null,
      patch: null,
    },
  ],
  context_neighborhood: [
    { path: "app/services/payments.py", content: "", size: 8140 },
    { path: "app/db/models.py", content: "", size: 5320 },
  ],
  skipped_context: [
    { path: "docs/api/refunds.md", reason: "too_large" },
    { path: "app/api/refunds.py", reason: "not_found" },
  ],
  review: {
    summary:
      "Adds a POST /refunds endpoint backed by a new Refund model, plus idempotency-key support on the payments service. The happy path and the duplicate-key path are both covered by tests. Two things stand out before merge: the idempotency key is trusted straight from the request without scoping it to the authenticated merchant, and the refund amount is validated after the charge is looked up rather than before, which leaves a window for a negative-amount refund to reach the ledger.",
    files_changed_overview: [
      {
        path: "app/api/refunds.py",
        change_type: "added",
        description: "New POST /refunds route with request/response schemas.",
      },
      {
        path: "app/services/payments.py",
        change_type: "modified",
        description: "Idempotency-key lookup and refund creation logic.",
      },
      {
        path: "app/db/models.py",
        change_type: "modified",
        description: "Refund table plus a unique index on the idempotency key.",
      },
      {
        path: "tests/test_refunds.py",
        change_type: "added",
        description: "Covers the happy path, duplicate keys and 404s.",
      },
      {
        path: "docs/api/refunds.md",
        change_type: "added",
        description: "Endpoint documentation and example payloads.",
      },
    ],
    review_comments: [
      {
        file: "app/services/payments.py",
        line: 118,
        risk_type: "security",
        comment:
          "The idempotency key is looked up globally rather than per-merchant, so one merchant can guess another's key and read back their refund record. Scope the query to the authenticated merchant id and make the unique index (merchant_id, idempotency_key).",
      },
      {
        file: "app/api/refunds.py",
        line: 44,
        risk_type: "logic",
        comment:
          "`amount` is validated after the charge is fetched, so a negative amount on a valid charge reaches `create_refund` before the guard runs. Move the bounds check into the request schema so it fails at parse time.",
      },
      {
        file: "app/db/models.py",
        line: 61,
        risk_type: "performance",
        comment:
          "`refunds.charge_id` has no index, and the reconciliation job filters on it every minute. Add an index alongside the unique idempotency constraint in the same migration.",
      },
      {
        file: "tests/test_refunds.py",
        line: 52,
        risk_type: "testing",
        comment:
          "The duplicate-key test asserts only the status code. Assert that the second call returns the same refund id too — otherwise a regression that creates a second row would still pass.",
      },
    ],
  },
};

// The page is served from :3001 and calls :8001, so fulfilled responses still
// need CORS headers or the browser rejects them before the app sees them.
const CORS = {
  "Access-Control-Allow-Origin": "http://localhost:3001",
  "Access-Control-Allow-Credentials": "true",
  "Access-Control-Allow-Headers": "Content-Type, Accept",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
};

async function mockApi(page) {
  await page.route("http://localhost:8001/**", async (route) => {
    if (route.request().method() === "OPTIONS") {
      return route.fulfill({ status: 204, headers: CORS });
    }
    const url = new URL(route.request().url());
    const body =
      url.pathname === "/auth/me"
        ? USER
        : url.pathname === "/pr/analyze"
          ? ANALYSIS
          : { message: "ok" };
    await route.fulfill({ json: body, headers: CORS });
  });
}

async function main() {
  await mkdir(OUT, { recursive: true });
  const browser = await chromium.launch();
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 2,
    colorScheme: "light",
  });
  await context.addInitScript(() => {
    const style = document.createElement("style");
    style.textContent = "nextjs-portal { display: none !important; }";
    addEventListener("DOMContentLoaded", () => document.head.append(style));
  });

  // 1. Login — signed out, so /auth/me must 401.
  const login = await context.newPage();
  await login.route("http://localhost:8001/**", (route) =>
    route.fulfill({
      status: 401,
      json: { detail: "Not authenticated" },
      headers: CORS,
    }),
  );
  await login.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await login.getByRole("link", { name: /login with github/i }).waitFor();
  await login.screenshot({ path: path.join(OUT, "01-login.png") });
  await login.close();

  // 2. Dashboard — signed in, nothing reviewed yet.
  const page = await context.newPage();
  await mockApi(page);
  await page.goto(`${BASE}/dashboard`, { waitUntil: "networkidle" });
  await page.getByLabel("Pull request URL").waitFor();
  await page.screenshot({ path: path.join(OUT, "02-dashboard-empty.png") });

  // 3. Dashboard — review rendered in the split pane.
  await page
    .getByLabel("Pull request URL")
    .fill("https://github.com/acme/payments-api/pull/482");
  await page.getByLabel("Review tone").selectOption("security_focused");
  await page.getByRole("button", { name: "Review" }).click();
  await page.getByText("Context map").waitFor();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, "03-dashboard-review.png") });
  await page.screenshot({
    path: path.join(OUT, "04-dashboard-review-full.png"),
    fullPage: true,
  });

  await browser.close();
  console.log(`Wrote screenshots to ${path.resolve(OUT)}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
