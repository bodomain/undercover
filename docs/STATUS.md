# Status

The claims pilot in `docs/PLAN.md`, the harness in `docs/PLAN_HARNESS.md` and the durable state in `docs/PLAN_DURABLE.md` are built: all six phases of each are done.

## Running it

- `npm run dev` starts the backend on port 8000, the agent's service on port 8002 and the dashboard on http://localhost:5173. It passes `.env` to each, so the backend runs on the Supabase database in `DATABASE_URL` when it's there, and on SQLite otherwise.
- `uv run -m backend.seed` rebuilds the SQLite database from `data/`, putting every claim back in the queue. On Supabase, `uv run --env-file .env -m backend.seed` does the same there. Reseed after pulling a change that alters the tables: the backend doesn't migrate an older database.
- `uv run -m agent` works the whole queue with the queue agent. `uv run -m agent --cap 5` works at most five claims and leaves the rest waiting. `uv run -m agent CLM-1001` works one claim with the claim agent alone. Each prints a report line per claim, and a queue run ends with its summary. All use the OpenAI Responses API with `OPENAI_API_KEY` from `.env`.

## Built

- `backend/`: SQLAlchemy Core over the database in `DATABASE_URL` when it's in the environment, else SQLite at `undercover.db` or the path in `UNDERCOVER_DB`, with every table in a schema of its own, `undercover`, on Postgres. Seeded from `data/` (never `data/evals/`) on startup when empty, and by `uv run -m backend.seed`. Each process holds at most 4 connections to the Supabase session pooler. A test checks that every operation follows the API rules.
  - Read operations: `health`, `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `list_handlers`, `list_steps`, `get_instructions`, `search_documents`, `read_section`, `calculate_payout`, `get_latest_run`.
  - Payout rules: `backend/payout.py` holds UnderCover's payout rules, from the Week 2 Day 1 lab, reading the plan limits from `data/plans.json`. The `calculate_payout` operation works out a payout from a policy record and the lines the caller sends, taking the approval limit from the settings in the database.
  - Workflow operations: `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off_claim`, `fail_claim`, `start_run`, `write_todos`, `finish_run`.
  - Claims: a claim moves from waiting to in progress to decided, or to waiting for sign-off when an approval pays over the limit in `company.json`. `pay_claim` refuses such a payout with a 403 until a handler signs off. A sign-off records who signed off and when, moves the claim back to in progress and pays nothing: it hands the claim to the agent's service, in the background, and stands if the service can't be reached. The agent pays the claim, and the payment records who signed off and when. Each start counts as an attempt. Nothing happens twice: a repeat of a recorded decision or payment counts as done and returns the claim, and a different decision on a decided claim is refused. `fail_claim` records the reason as an `error` step and puts the claim back to waiting, or after its second attempt leaves it `left_for_handler`.
  - Runs: a run has a cap, a to-do list that `write_todos` replaces whole, and a summary recorded by `finish_run`.
  - Documents: seeding stores the policy wording and the claims manual in a `documents` table with their titles, and the backend splits both into their numbered sections. `read_section` returns one section with its document's title, and `search_documents` finds the sections that mention a word or phrase.
  - Instructions: `backend/instructions/queue.md` for running the queue and `claim.md` for working a claim. Each gives the agent its goal, what it has to work from and what done looks like, and leaves the steps to the agent and to the manual. `get_instructions` serves both, with the claim instructions followed by the contents of the wording and the manual.
- `agent/`: `api.py` is the agent's only way to the backend, with one function per operation, at `UNDERCOVER_API` in the environment or `http://127.0.0.1:8000`. `tools.py` holds every tool. `harness.py` builds and runs the agents. `uv run -m agent` loads `.env` and prints each claim's report line and the run's summary. Both agents use `gpt-6-luna` with low reasoning effort, a 120 second timeout and 5 retries.
  - The claim agent is a hand-written LangGraph graph, with its own state, nodes and edges, in place of `create_agent`. Its nodes do what the middleware did: the model node records every message and tool call as a step on the claim and stops after 30 model calls, and the tools node, LangGraph's `ToolNode`, records each tool result as a step, plus a `reading` step for each section `read_section` returns, and returns the backend's refusals to the model. The claim agent has seven tools named after backend operations: `get_claim`, `get_policy`, `get_claim_history`, `search_documents`, `read_section`, `record_decision` and `calculate_payout`. It has no payment tool: the route node reads the claim's record back from the backend, an approval the backend holds pauses the graph at the `approval` node with LangGraph's `interrupt()`, and the `pay` node pays every other approval, where a repeat of a recorded payment counts as done.
  - Progress is saved after every step with LangGraph's Postgres checkpointer, in the same Supabase database in the `undercover` schema, invoked with `durability="sync"`. Without `DATABASE_URL`, as in the tests, the graph checkpoints in memory. `work_claim(claim_id, agent)` starts a waiting claim as a new attempt on a new thread, or carries on a claim in progress on its saved thread without a new attempt. Any failure, or finishing without a decision, is recorded with `fail_claim`, and a claim decided before a failure keeps its decision. It returns one line built from the backend's record, like `CLM-1001  approve  $420.00` or `CLM-1004  failed: ..., back in the queue`.
  - The agent's service, `agent/service.py`, is the agent's entry point as a small FastAPI service of its own, the fourth part of the agent beside `api.py`, `tools.py` and `harness.py`. `npm run dev` starts it on port 8002, beside the backend and the dashboard. Its one operation, `signed_off`, picks up the claim a sign-off names, resuming the claim's paused graph on a checkpointer connection of its own for the request, because Supabase closes connections that sit idle between sign-offs.
  - Tracing: when the Langfuse keys are in the environment, each claim's work is traced to Langfuse in one session named after the claim and its thread. Without the keys nothing is sent.
  - `run_queue(cap, llm, claim_llm)` first finishes a run a restart stopped, then carries on with any claim a restart or a sign-off left in progress, and only then starts a run and a queue agent with `list_claims`, `write_todos` and `work_claim`, which read the run from the agent's `RunContext`. It can't tell a claim a stopped run left behind from one that `uv run -m agent CLM-...` is working at the same moment, so don't start a run while a single claim is being worked. The queue agent chooses the claims and their order and keeps the to-do list. `work_claim` starts a waiting claim as a new attempt or carries on one in progress on its saved thread, and refuses a new claim beyond the cap, which a claim the backend won't start doesn't count toward. Claims are worked one at a time, even when the queue agent hands several over in one message, so the cap always holds. When the queue agent tries to finish with claims missed within the cap, the harness names them, oldest submitted first, at most twice. Its last reply is recorded as the run's summary, and a failure of the queue agent finishes the run with the error.
- `dashboard/`: styled to `BRAND.md` in light and dark mode. The queue and a claim page refresh every two seconds.
  - The queue (`/`): counts by state, the latest run with its to-do list and summary, and a line per claim. Claim ids in the to-do list link to the claim.
  - A claim (`/claims/:claimId`): its policy, earlier claims, the decision and payment, the sections the agent read, the agent's steps as it works, including failed attempts, and a sign-off form for a held payout. It says when a claim is back in the queue after a failed attempt or left for a handler.
  - The agent's instructions (`/instructions`): for running the queue and for working a claim, read only.
- `e2e/`: tests of the three pages, the agent's steps appearing on a claim page, a handler signing off a held payout, the to-do list being ticked off on the queue, and a claim that fails twice being left for a handler. Playwright runs its own backend on port 8001 with `e2e/undercover.db`, and its own dashboard on port 5174, so it can run next to `npm run dev`.

## Review of the harness

On September 30, 2026, the head of engineering's review (`docs/HUMAN_REVIEW_HARNESS.md`) found that the harness was unfit for a PR:
- The agent had more than 20 hard-coded backend URLs and two ways of calling the backend.
- `queue.py` reached into `main.py`.
- The tools were spread across files, and state was passed through closures instead of LangChain's `context_schema`.
- The instructions were step-by-step scripts.

The agent was rebuilt as `api.py`, `tools.py` and `harness.py`, and the instructions were rewritten as goals. Fresh reviewers then went through the backend, the dashboard and the tests, and their fixes are in the same change.

These problems passed every check. Each phase was built, checked against its criteria and committed, and nobody read the code the way a reviewer reads a PR. `docs/CODE_STANDARDS.md` now sets the structural rules the review found broken. `docs/PROCESS.md` now requires a review by a fresh subagent before every commit, and a design in every plan.

## Last live run

On December 22, 2026, after reseeding Supabase, `uv run -m agent --cap 5` on the default model (`gpt-6-luna`) worked five claims:

- CLM-1001 was approved and paid $420.00 by the claim graph's pay step.
- CLM-1008 was approved for $2,240.00 and CLM-1011 for $1,150.00, both pausing the graph and waiting for sign-off. CLM-1008, signed off on the dashboard as Priya Raman, was decided and paid within three seconds, the payment recording her and the time.
- CLM-1010 and CLM-1015 were declined.

A run killed partway through CLM-1018 carried on the next time it ran: CLM-1018 was decided on its original thread, with one attempt and one decision, the run the stop interrupted was finished by the next one, and five fresh claims were worked within the cap. During the run Supabase held six connections in all. The held claim's Langfuse session, named after the claim and its thread, holds traces from before and after the sign-off.

An earlier run on September 30, 2026, with `deepseek/deepseek-v4.1-flash` and the instructions rewritten as goals, worked the five longest-waiting claims in 2 minutes 9 seconds with the same decisions.

For the pilot, on September 27, 2026, `uv run -m agent` with `openai/gpt-6-luna` worked all 25 claims in 2 minutes 47 seconds: 17 approve, 5 decline and 3 refer.
