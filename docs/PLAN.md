# UnderCover claims pilot plan

The pilot takes the 25 claims in `data/claims.json` from a waiting queue through an agent decision. Handlers can see the full claim, follow the agent's progress, read its instructions, and sign off on approvals over $1,000. Payments are simulated by recording them in SQLite. The policy wording governs decisions. The pilot has no sign-in or customer messaging.

## Phase 1 — Seed SQLite and expose the claims queue

Keep the existing FastAPI app and health endpoint. Seed a local SQLite database from an explicit list of claims, policies, customers, plans and add-ons, handlers, and the company approval limit. Preserve the order in `claims.json` as the queue order and initialize each claim as waiting. Keep seed writes repeatable without resetting workflow state. Provide a queue summary and a claim detail response that joins the claim, its policy and plan, and the customer's prior claims. Serve the full policy wording through a dedicated read endpoint. This gives the agent and dashboard a shared source of claim data.

- [x] `GET /api/health` returns 200 with `{"status":"ok"}`. On a fresh database, `GET /api/claims` returns exactly 25 waiting claims in source order, beginning with `CLM-1001`.
- [x] `GET /api/claims/CLM-1001` returns 200 with the story, dates, itemized amounts, supporting document text, policy, plan, and prior claims. An unknown claim returns 404.
- [x] `GET /api/policy-wording` returns 200 with the text of `data/policy_wording.md`. A seed test limited to the named inputs and policy wording passes without any other data files. The API exposes neither the claims manual nor evaluation data.
- [x] Tests on temporary SQLite databases confirm that restarting or re-running seed initialization preserves the record count, queue order, and any changes already made to a claim.
- [x] The OpenAPI schema has a unique, explicit `operation_id` and a one-line endpoint description for each operation. Each declared input is required. `npm run check:python` passes with at least 80% coverage.

## Phase 2 — Enforce decisions, sign-off, and payment

Store workflow status separately from the decision. A run starts a waiting claim and moves it to in progress. A decline, referral, or approval of $1,000 or less moves it to decided. An approval above $1,000 moves it to waiting for sign-off and retains the approved amount and rationale. Treat referral as a recorded decision for this pilot. Store monetary values as integer US cents and expose the currency in the UI.

Add separate start, decision, payment, and sign-off operations under `/api/claims/{claim_id}`. Require a thread ID on start and agent-run updates, and condition the updates on the matching active run. The decision records the outcome, a two- or three-sentence explanation, and the relevant policy section. An approval also requires a positive payout. The separate payment operation requires the amount and checks it against the recorded approval. Store at most one simulated payment per claim. On handler sign-off, record the handler and the payment together in one transaction using the same payment guard. These database-backed checks apply even when a caller invokes the payment operation directly.

- [x] `POST /api/claims/{claim_id}/start` with a thread ID returns 200 and `in_progress`. A second start or a decision submitted by a different thread returns 409 and leaves the claim intact. Tests also cover attempts to overwrite recorded decisions.
- [x] `POST /api/claims/{claim_id}/decision` returns 200 with the persisted outcome, explanation, and policy section. Approvals below and at $1,000 become `decided`. A $1,000.01 approval becomes `waiting_for_sign_off`. Declines and referrals become `decided` with no approved payout.
- [x] `POST /api/claims/{claim_id}/payment` returns 409 before an approval exists, after a decline or referral, while sign-off is pending, or for an amount that differs from the approval. Malformed amounts and approvals without a positive payout return 422. Attempts to pay a smaller amount while sign-off is pending leave the payment ledger empty.
- [x] A payment for a matching, eligible approval returns 200. A repeated request returns the existing payment. Tests check that competing requests produce only one payment and that failed writes leave the claim and payment records consistent.
- [x] `GET /api/handlers` returns the eligible signers. `POST /api/claims/{claim_id}/sign-off` with an eligible handler ID returns 200, moves a pending claim to `decided`, and records the exact approved amount as paid. Invalid handlers or incompatible claim states leave the records unchanged. Repeating sign-off leaves the original sign-off and payment intact.
- [x] `npm run check:python` passes, including tests for the payment boundary and database transactions.

## Phase 3 — Run the agent from the command line

Keep the LangChain `create_agent` entry point `run(claim_id, thread_id)` and the existing OpenRouter model configuration. Load the agent's system instructions from a read-only backend endpoint, and have it read the claim and policy wording through API-backed tools. Instruct it to apply the policy and plan limits, calculate the payout when it approves, and cite the policy in a two- or three-sentence explanation. Use Python to start the run, save the model's outcome through the decision operation, and request a simulated payment through the separate operation for approvals at or below the limit.

Write timestamped activity to SQLite as steps happen, using brief descriptions of observable actions such as reading the claim, checking the wording, or recording a decision. Expose activity in order through the API. If a handled failure occurs before a decision, record the failure and return that run's claim to waiting for a retry. If the decision was already saved, retain it and allow an eligible unpaid approval to be completed through the payment operation.

- [x] `GET /api/agent/instructions` returns 200 and the same system instructions passed to `create_agent`. Stub-model tests capture the instructions and API inputs, showing that the agent receives the claim, policy and plan, prior claims, and full policy wording. The model tests run without credentials or network calls.
- [x] Stub-model tests exercise approval, decline, and referral through `run(claim_id, thread_id)` and the real FastAPI operations. A small approval records a simulated payment. A larger approval ends waiting for sign-off with no payment. Declines and referrals each retain their reasons and policy citation.
- [x] In a stub run paused between steps, `GET /api/claims/{claim_id}/activity` returns 200 and the steps already recorded for that claim in order. A handled failure before the decision returns the claim to waiting, and a new run can retry with a fresh thread ID. A failure during payment preserves the saved decision, and a payment retry records exactly one payment.
- [x] CLI tests verify that `uv run -m agent` attempts waiting claims sequentially in queue order and skips other states. `uv run -m agent CLM-1001` targets only that claim. The output identifies each claim and its outcome or failure. A failed claim yields a nonzero exit status while allowing the remaining queue to run. Invalid usage or an unknown claim yields a clear error and a nonzero exit status.
- [x] Configuration tests verify `openai/gpt-6-luna` with low reasoning effort by default and honor `MODEL_NAME` when set. `npm run check:python` passes with the stub model.

## Phase 4 — Build the handler's read views

Use the existing React, Vite, and TypeScript app and its API proxy. The queue shows claim IDs, summaries, amounts claimed, and all four workflow states. A claim detail view shows the claim, supporting documents, policy and relevant plan terms, claim history, and any decision, explanation, policy citation, and payment status. Add a read-only agent instructions view that fetches the same backend text used by the agent. Use the typography, palette, and rounded surfaces from [BRAND.md](BRAND.md), with clear text labels for each status and US dollar formatting.

- [x] With `npm run dev` and a fresh seed database, open the queue using Playwright MCP. Verify 25 rows in queue order and navigate to `CLM-1001`. Its detail shows the story, itemized amounts, supporting documents, policy, and prior claims. The claimed amount appears as `$420.00`.
- [x] In Playwright MCP, inspect a claim with a recorded decision and verify that the outcome, reason, policy section, and any approved and paid amounts are distinguishable. Open Agent Instructions, compare the text to `GET /api/agent/instructions`, and verify that the screen has no editing controls.
- [x] Use Playwright MCP at desktop and narrow widths to verify that the queue, claim details, and instructions remain readable and navigable. React tests cover loading, empty, missing-claim, and API error states, the four workflow labels, and money formatting.
- [x] `npm run check:ts` passes with strict TypeScript and at least 80% coverage.

Browser verification used the project's Playwright Chromium because Playwright MCP could not launch its configured Chrome executable.

## Phase 5 — Show live activity and let handlers sign off

Poll the queue and selected claim's detail and activity while the dashboard is open. This lets a handler watch a separate CLI run without refreshing the page. Display timestamped steps on the claim, and offer an eligible handler selector and sign-off action only while the claim is waiting for sign-off. Refresh claim state after submitting so the UI reflects what the backend recorded.

- [x] In Playwright MCP, open a waiting claim and advance a deterministic run through the backend in several steps. Verify that the open dashboard shows in progress, adds activity as each step is recorded, and updates the detail and queue to the final state without a manual refresh.
- [x] In Playwright MCP, open an approval above $1,000. Verify it shows waiting for sign-off and no payment. Pick an eligible handler, sign off, and verify that the detail shows decided, the handler's name, and the exact payment amount. Reload and verify the same result and that the sign-off action is no longer available.
- [x] React tests verify that sign-off appears only for eligible claim states, submits the chosen handler once while the request is pending, and handles a stale or failed submission without showing a payment as successful. Activity updates stay scoped to the current claim when the user navigates. `npm run check:ts` passes.

Live updates and sign-off were also verified in the project's Playwright Chromium.

## Phase 6 — Verify the pilot and document how to run it

Exercise the working application with isolated SQLite state and deterministic outcomes. Keep the end-to-end checks repeatable on Windows and macOS with the existing npm and uv workflow. Use temporary test data for mutations so repeated runs leave the developer's queue intact.

- [x] `npm run e2e` passes against the real backend and dashboard, covering queue-to-detail navigation, read-only instructions, activity and status updates, direct payment blocked before sign-off, and exactly one payment recorded after sign-off. Tests use a stub model or deterministic API steps and run without an OpenRouter key.
- [x] Run `npm run check` and verify exit status 0, including Ruff, Pyright, pytest, ESLint, Prettier, TypeScript, Vitest, and Playwright. Confirm the existing 80% coverage thresholds pass for Python and TypeScript.
- [x] `docs/STATUS.md` lists `uv sync`, `npm install`, `npm run dev`, `uv run -m agent`, `uv run -m agent CLM-1001`, and `npm run check`, along with the local URLs, database location, and how to set `OPENROUTER_API_KEY` and `MODEL_NAME` in `.env`.

During implementation, verify and tick each phase's criteria, update [STATUS.md](STATUS.md), and commit the phase with the pre-commit hook. Stub tests verify the workflow. Measuring decision and payout accuracy against handler decisions is a separate evaluation, with the answer key kept outside the agent, API, and queue. Access to `data/evals/` requires a request from the student.
