# Plan: durable state, in docs/DURABLE.md

From the brief: "For consistency with the course, please read `labs/week2day3.ipynb` and build the solution in the same style as the lab. Where the lab and this brief differ, follow the brief." This plan follows both: the graph, the checkpointer and the pause-and-resume flow are built in the lab's style, and every place the brief asks for something else — the backend's own operations instead of the lab's payments table, the `undercover` schema instead of `lab`, the limit from our settings instead of the lab's constant — the brief wins.

Each phase leaves `npm run check` green and is committed before the next one starts. When it's done, the backend runs on the Supabase database in `DATABASE_URL` (or on SQLite when it isn't set), the claim agent is a hand-written LangGraph graph whose progress is saved after every step, a payout over the limit pauses it for a handler, a sign-off picks the claim back up and the graph pays it, and a claim stopped partway carries on from where it got to.

## Design

### The claim agent as a graph

The claim agent becomes a hand-written LangGraph graph in `agent/harness.py`, replacing `create_agent` for claims. The queue agent stays on `create_agent`. The graph has the shape of the lab's, with our backend's operations in place of the lab's own tables:

- **State** (`ClaimState`): `messages` (added with `add_messages`), `claim_id`, `payout` and `model_calls`.
- **`agent`** calls the model with the claim tools, records each reply as a `message` step and each tool call as a `tool_call` step on the claim, and counts its calls. Over 30 model calls it raises, as `ModelCallLimitMiddleware` does today.
- **`tools`** runs the tools with LangGraph's `ToolNode`, with tool errors returned to the model as tool messages, as `ToolErrorMiddleware` does today, and records each result as a `tool_result` step, plus a `reading` step for a section `read_section` returns.
- **`route`** reads the claim from the backend and picks the way on: no decision, or a decline or referral, ends the graph; an approval the backend holds (status `waiting_for_sign_off`) goes to `approval`; any other unpaid approval goes to `pay`, carrying its payout in the state. The graph never applies the limit itself: the backend's status is what says a claim needs a sign-off.
- **`approval`** pauses the graph with LangGraph's `interrupt()`, offering the claim, the payout and the reason. Nothing is recorded before the interrupt, because the node runs again from the top on resume.
- **`pay`** pays the claim through the backend's `pay_claim`. A repeat, after a restart, returns the claim as already paid, so the step is safe to run twice.

Edges: `START` → `agent`; after `agent`, `tools` when the model called a tool, else `route`; `tools` → `agent`; `route` → `approval`, `pay` or `END`; `approval` → `pay`; `pay` → `END`.

The claim agent loses its `pay_claim` tool and gains `calculate_payout`. Its tools become `get_claim`, `get_policy`, `get_claim_history`, `search_documents`, `read_section`, `record_decision` and `calculate_payout`, and its instructions change to match: paying is the system's job, and an approval over the limit simply waits.

### A sign-off picks the claim back up

Today a sign-off pays the claim. Now it hands the claim back to the agent:

1. The agent approves a payout over the limit. `record_decision` holds the claim as `waiting_for_sign_off`, as today, and the graph pauses at `approval` with everything it has worked out saved.
2. A handler signs off on the dashboard. `sign_off_claim` records who signed off and when on the claim, moves it back to `in_progress`, pays nothing, and then tells the agent's service, in the background, without waiting and without minding if the service can't be reached.
3. The agent's service resumes the claim's thread with `Command(resume=...)`, the graph runs `pay`, and `pay_claim` pays the payout, recording who signed off and when. The claim is `decided`.

If the agent isn't running when the sign-off comes, the next run picks the claim up instead, and pays it the same way. Between the sign-off and the payment the claim shows as in progress, with the sign-off visible on the claim.

### Work survives a restart

The graph's progress is saved after every step by LangGraph's Postgres checkpointer, in the same Supabase database, invoked with `durability="sync"`. Each claim's thread id is the checkpointer's thread id, so a saved claim can always be found again. The agent stays synchronous, with the synchronous checkpointer, because async Postgres connections don't work with Windows' default event loop. Where `DATABASE_URL` is absent — in the tests, which never touch the network — the graph checkpoints in memory instead, and everything else works the same.

`work_claim` then works one claim either way: a claim in progress is resumed on its saved thread, without counting a new attempt; a waiting claim is started as a new attempt on a new thread. `run_queue` first resumes every claim in progress, finishing any run a restart left running, and then works the waiting claims as it does today. A claim that fails with an error still goes back to the queue through `fail_claim`, and starts afresh on its next attempt, on a new thread.

No claim is decided or paid twice, whatever the agent does: the backend treats a repeat of the decision or the payment already recorded for a claim as done, and returns the claim. A different decision on a decided claim is still refused.

### The database

The backend moves from Python's `sqlite3` to SQLAlchemy Core, so each query is written once for SQLite and Postgres. `backend/database.py` keeps its job — the tables, the seeding and the connection — and `backend/main.py` keeps its job, with its queries rewritten in Core.

- When `DATABASE_URL` is in the environment the backend connects to the Supabase session pooler; when it isn't, it uses the SQLite file as today. `npm run dev` passes `.env` to every process it starts, and the tests never see `DATABASE_URL`, so they keep running on SQLite with no network.
- Every table, the checkpointer's included, lives in a schema of its own, `undercover`, set on the Postgres connection with `search_path` so the queries stay the same on SQLite.
- The free plan allows 15 connections at once through the session pooler, across every process, so each process uses at most 4: the backend's engine is capped at a small pool, and the agent's service and a run each hold one checkpointer connection.
- Reseeding works on both: `uv run -m backend.seed` on SQLite, `uv run --env-file .env -m backend.seed` on Supabase.

The claim, payment and backend rules above need two changes to the tables: the claim records a sign-off's handler and time, and the payment records who signed off and when it was signed off, so a payment made after a pause shows the sign-off it needed.

### The payout rules

`labs/week2day1_payout.py` becomes `backend/payout.py`, reading the plan limits from `data/plans.json` as it does today, with the approval limit left to the backend's settings instead of the lab's constant. A new backend operation, `calculate_payout`, works out a payout from the policy record in the database and the lines the caller sends, and returns the calculation, the payout and whether it needs sign-off. The claim agent calls it through a tool of the same name, as the lab's agent does.

### Tracing in Langfuse

Every claim the agent works goes to Langfuse through the `CallbackHandler` from `labs/week2day1.ipynb`, in one session named after the claim and its thread, so a claim's work is easy to find together, including across a pause and its resume. The handler is only created when the Langfuse keys are in the environment: `npm run check`, with `.env` moved out of the way, never traces and never reaches the network.

### The agent's service

`agent/service.py` is the agent's entry point as a small FastAPI service of its own, a fourth part of the agent beside `api.py`, `tools.py` and `harness.py`. It builds the graph with the Postgres checkpointer when it starts, and its one operation, `signed_off`, resumes the claim a sign-off names. The backend reaches it at `UNDERCOVER_AGENT` in the environment, or `http://127.0.0.1:8002`, and `npm run dev` starts it beside the backend and the dashboard. `uv run -m agent` still starts runs from the command line.

### Modules and dependencies

Checked against `docs/CODE_STANDARDS.md`:

- `backend/payout.py` holds the payout rules alone, and nothing else reaches into `data/plans.json`.
- `backend/database.py` owns the tables, the seeding and the connection, for SQLite and Postgres alike; `backend/main.py` owns the operations and their rules, through SQLAlchemy Core.
- `agent/api.py` stays the agent's only way to the backend, one function per operation, and gains `calculate_payout`. The backend's call to the agent's service is the backend's own, at an address from the environment, written once.
- `agent/tools.py` holds every tool: the claim agent's seven, the queue agent's three.
- `agent/harness.py` builds and runs the agents: the claim graph, with the nodes doing what the middleware did, and the queue agent as today. `agent/service.py` builds the graph once and serves sign-offs; it reaches the backend only through `agent/api.py`, and the graph only through `agent/harness.py`.
- The instructions in `backend/instructions/` stay goals: the claim instructions say what the payout tool is for and that the system pays an approval, never in what order to work.

### How the criteria are checked

Backend and agent behavior is checked with pytest on SQLite, never calling a model: a stub model scripts the graph's replies, as the tests do today. The database and the live behavior are checked against `npm run dev` on the Supabase project in `.env`, looking at the tables through the Supabase MCP server. Pages are checked in the browser with the Playwright MCP server. Only the criteria marked **Live** call the real model; each live run reseeds first and is capped at five claims. `npm run check` is run with `.env` moved out of the way, so it needs no Supabase, Langfuse or model.

## Phase 1: The payout rules, and tracing in Langfuse

Bring the payout rules into the backend as the `calculate_payout` operation, give the claim agent the tool, and trace every claim in Langfuse.

- [x] A pytest test of `calculate_payout` with the lab's example — `POL-2201` is only in the lab's own data, so `POL-2007`, the same Economy plan with the same limits, stands in for it: baggage, a $239.99 suitcase and three $74.97 T-shirts, $100 paid by others — returns the calculation from the lab, a payout of 24.97 and `needs_sign_off` false
- [x] pytest covers the rules the operation applies: the Electronics Plus limit, the $100 cash limit, the deductible, the benefit maximum and the trip-cost cap, and an approval over the limit returning `needs_sign_off` true
- [x] The approval limit comes from the settings in the database, seeded from `data/company.json`: `grep -rn "1000" backend --include=*.py` finds nothing outside `backend/tests/`
- [x] An unknown policy id returns 404 from `calculate_payout`
- [x] The OpenAPI test passes with the new operation: an `operation_id`, a one-line docstring and no optional inputs
- [x] A stub model test: the claim agent calls `calculate_payout` and records the payout it returns
- [x] A stub model test: the model's system prompt tells it to work out an approved payout with the payout tool
- [x] `grep -rn "data/" agent` finds nothing: the agent reaches the rules only through the backend
- [x] A stub model test traces a claim, and with the Langfuse keys set the trace lands in one session named after the claim and its thread; with the keys unset, as under `npm run check`, nothing is sent and the test still passes
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 2: Our records on Supabase

Move the backend's database to SQLAlchemy Core, so the same queries run on SQLite and on the Supabase database in `DATABASE_URL`, with every table in the `undercover` schema.

- [x] `uv run -m backend.seed`, with no `DATABASE_URL`, still prints `Seeded 25 claims, 50 policies, 49 customers and 3 handlers into undercover.db`
- [x] `uv run --env-file .env -m backend.seed` reseeds Supabase; through the Supabase MCP server the `undercover` schema holds our tables, and `claims` has 25 rows all `waiting`
- [x] With `DATABASE_URL` passed by `npm run dev`, `curl -s localhost:8000/api/claims` returns the 25 claims from Supabase
- [x] The backend uses Supabase only when `DATABASE_URL` is in its environment: the dev scripts pass `.env`, and pytest, run without it, never opens a network connection
- [x] The backend's engine holds at most 4 connections: during the dev run above, `pg_stat_activity` through the Supabase MCP server shows at most 4 connections whose user is postgres from the backend
- [x] `backend/main.py` and `backend/database.py` import no `sqlite3`; every query is written once in SQLAlchemy Core
- [x] Every existing pytest suite passes unchanged on SQLite, with `.env` moved out of the way
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 3: The claim agent as a LangGraph graph

Rebuild the claim agent as the hand-written graph in the design, paying as a step of the graph, pausing at `interrupt()` when the backend holds a payout, saving its progress with the synchronous Postgres checkpointer, and making the backend treat a repeated decision or payment as done. The instructions change to match: the system pays an approval; the agent no longer has `pay_claim`.

- [x] A pytest test checks the claim agent's tools are exactly `get_claim`, `get_policy`, `get_claim_history`, `search_documents`, `read_section`, `record_decision` and `calculate_payout`
- [x] Stub model test, an approval within the limit: the graph pays straight after the decision. The claim is `decided`, paid exactly its payout, with every step recorded in order — messages, tool calls, tool results and readings — as the middleware recorded them
- [x] Stub model test, an approval over the limit: the graph pauses at the approval node, `invoke` returns the interrupt's value, and the claim is `waiting_for_sign_off` with no payment
- [x] Stub model test, a refusal: a backend refusal reaches the model as a tool message and the graph carries on
- [x] Stub model test, the limit: the 31st model call raises, the claim fails and goes back to the queue
- [x] Backend tests, nothing happens twice: a second `record_decision` with the same decision and payout returns the claim as done; a different decision on a decided claim returns 409; a second `pay_claim` returns the recorded payment instead of 409
- [x] Stub model test, a claim stopped partway: the stub fails after the claim's first steps; the claim stays in progress with its steps; working it again resumes the same thread, with the attempts unchanged, and the claim ends decided with one decision
- [x] Stub model test, a claim that fails with an error: it goes back to the queue through `fail_claim`, and its next start is a new attempt on a new thread, from a clean start
- [x] `uv run -m agent CLM-1005` works a claim end to end against the Supabase-backed backend, and through the Supabase MCP server the `undercover` schema holds the checkpointer's tables, with the claim's steps saved as checkpoints on its thread
- [x] **Live**: after reseeding Supabase, a run capped at five claims works five claims, printing a report line each
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 4: A sign-off picks the claim back up

A sign-off records who signed off and when, hands the claim back to the agent's service, and the graph pays it. The backend's sign-off no longer pays.

- [x] Backend tests: `sign_off_claim` on a held claim records the handler and the time, moves the claim to `in_progress`, pays nothing, and returns the claim; a second sign-off returns 409; `pay_claim` on the signed-off claim pays its payout, recording who signed off and when, and the claim is `decided`; `pay_claim` before any sign-off still returns 403
- [x] The backend tells the agent's service after the sign-off is saved, at `UNDERCOVER_AGENT` in the environment or `http://127.0.0.1:8002`, without waiting for the payment, and the sign-off stands when the service can't be reached
- [x] `agent/service.py` serves `signed_off` and resumes the claim's thread with `Command(resume=...)`; `npm run dev` starts it beside the backend and the dashboard. It takes a fresh database connection per sign-off, because Supabase closes connections that sit idle between them
- [x] Stub model test: a claim paused over the limit, signed off through the backend and resumed, is paid once, and the payment records the handler and the sign-off time; the claim shows as in progress between the sign-off and the payment
- [x] Stub model test: a sign-off that arrives while the agent is away is picked up by the next run of the graph, not lost
- [x] The e2e tests run a stand-in service on port 8003 in place of the agent's, and the backend they start is pointed at it: a handler signing off on the dashboard sends `signed_off` to the stand-in, and the claim page shows In progress with the sign-off, without the payment
- [x] vitest covers the claim page between sign-off and payment: the sign-off's handler and time are shown while the claim is in progress
- [x] **Live**, in the browser (the Playwright MCP server couldn't run here, so the repo's own Playwright drove the same check): a claim held over the limit, signed off on the dashboard, shows as paid within five seconds, with the handler and the time. It was decided and paid within 3.2 seconds
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 5: Work that survives a restart

A run first carries on with every claim a stopped run or a sign-off left in progress, finishes a run a restart left running, and then works the queue as it does today.

- [x] Stub model test: a run stopped partway through a claim is finished by the next run, which resumes the claim on its saved thread with the attempts unchanged and one decision, and the stopped run is recorded as finished
- [x] Stub model test: a claim signed off while the agent was away is paid by the next run, once, with the sign-off recorded
- [x] Stub model test: a claim that failed with an error starts afresh on the next run, on a new thread and a new attempt
- [x] Stub model test: `uv run -m agent CLM-1001` resumes a claim in progress on its thread instead of refusing it, and still refuses a claim waiting for sign-off
- [x] **Live**: a run capped at five claims, killed after a claim's first steps, carries on with the same thread the next time it runs — the claim's `thread_id` and attempts are unchanged, with one decision — and the run finishes the queue within its cap
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 6: The docs, and the checks on the live system

Update the documents to describe the product as it now is, and check everything the brief's "what done looks like" asks for on the live system.

- [x] `docs/SPEC.md`: the section on working the queue describes the payout tool, the pause for a sign-off, the payment after it and work that survives a restart; the Rules are untouched
- [x] `docs/TECH_STACK.md` describes the four parts of the agent, the claim agent as a LangGraph graph with the Postgres checkpointer, and the backend on SQLAlchemy Core over SQLite or Supabase
- [x] `docs/CODE_STANDARDS.md` lists the agent's service as its fourth part
- [x] `docs/PROCESS.md` and `docs/STATUS.md` describe how to run it: `npm run dev` starting the backend, the agent's service and the dashboard; reseeding on SQLite and on Supabase; `uv run -m agent` and its cap; the live run's results
- [x] **Live**: after reseeding Supabase, a run capped at five claims on the default model works five claims; a claim over the limit waits for a sign-off; signed off on the dashboard (the Playwright MCP server couldn't run here, so the repo's own Playwright drove the same check), it shows as paid within five seconds, with the handler and the time. Signed off as Priya Raman, CLM-1008 was decided and paid within 3.1 seconds
- [x] **Live**: during the run, `pg_stat_activity` through the Supabase MCP server shows no more than 12 connections whose user is postgres
- [x] **Live**: through Langfuse's API, the held claim's session holds traces from before and after the sign-off, in one session named after the claim and its thread
- [x] `npm run check` is green with `.env` moved out of the way, with the stub model tests named in the brief: the payout operation; the pause before a payout over the limit; a sign-off resuming the claim and paying it once; a claim stopped partway carrying on from its last step with the same attempt and one decision; a claim that fails with an error starting afresh; and a repeated decision or payment counting as done

## Not in this plan

- Rejecting a held payout. A handler can only sign off for now, as the brief says.
- The move to AWS, sign-in, real payments and messages to customers, as `docs/SPEC.md` says.
- Scoring the agent against the handlers' decisions in `data/evals/`.
