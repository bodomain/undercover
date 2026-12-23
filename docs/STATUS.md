# Status

The pilot, harness and durable claim graph are built. The swarm adds dashboard dispatches, evaluation runs and the Scoreboard. The implementation and verification checklist is in [PLAN_SWARM.md](PLAN_SWARM.md).

## Running it

- `npm run dev` starts the backend on port 8000, the agent service on port 8002 and the dashboard at http://localhost:5173. The backend and agent service load `.env`.
- `npm run seed` rebuilds the configured Supabase database from `DATABASE_URL`, or SQLite when no database URL is set. It restores the queue and clears run history, evaluation copies and checkpoints. Use `uv run -m backend.seed` to seed SQLite when `DATABASE_URL` is absent from the shell. Reseed once to install the swarm schema when moving from the durable build.
- Choose 1–25 claim agents and start a dispatch from the queue. The default is 3. The run lists claim states, elapsed time, estimated model cost and the final summary. Use the Scoreboard to evaluate either labelled set, with the full set or its five tiny claims.
- `uv run -m agent CLM-1001` works one named claim. Use the CLI when the claim is outside active service work. The claim agent uses `OPENAI_API_KEY` and defaults to `gpt-6-luna` with low reasoning effort. An OpenAI model ID in `MODEL_NAME` overrides that selection.

## Recovery and accounting

A dispatch resumes persisted work on Supabase and picks up waiting claims in submission order. A model rate limit or timeout retries on the same attempt. An exhausted transient retry leaves the claim available for the next dispatch. Other errors use the backend's two-attempt rule. Sign-off resumes a queue claim on its own thread, and the backend records the payment only once. SQLite's in-memory checkpoints last for the life of the agent process.

Dispatch and evaluation starts share one active slot. Restarting the agent service marks interrupted runs stopped and removes ended evaluation checkpoints. Evaluation copies stay out of the queue and retain their evidence, decisions, steps and metrics for review. A copied approval over the sign-off limit is a finished evaluation outcome. The backend keeps handler answers in the scoring tables.

Estimated cost uses the input, cache and output token counts OpenAI reports. Each run gets the usage and active work recorded during that run, including failed attempts. The active time leaves out days spent waiting for a handler and the backoff between worker invocations. Langfuse traces use a session per claim thread and a tag for each dispatch or evaluation.

## Live checks on December 23, 2026

The N=3 dispatch was interrupted after three claims had saved work. The restarted N=25 dispatch resumed those claims on their original threads and attempts and reached 25 active claims. It finished all 25 with 19 approvals, 3 declines and 3 referrals. Three approvals remained held for sign-off. The later sign-off of CLM-1008 paid $2,240.00 and appeared in the dashboard after 2.9 seconds.

The N=25 dispatch took 230.3 seconds against 4,167 seconds of recorded active claim work, including failed attempts. It recorded $0.0325 in estimated model cost. The first run ended before any N=3 claim finished, so it did not provide a complete per-claim timing baseline. The first N=25 run exposed connection-pool timeouts while synchronous request threads waited for one of four connections. Requests now wait asynchronously before checking out a connection. PostgreSQL's `pg_stat_activity` showed at most 10 `postgres` sessions during the sampled dispatch, excluding the diagnostic connection.

Both live evaluations left the queue at 23 decided and 2 waiting for sign-off, and the backend cleared the evaluation checkpoints. The full evaluation made a decision on all 25 copies without a claim error. One tiny held-out copy finished without recording a decision on either attempt and was scored as a referral.

| Evaluation | Decision accuracy | Accuracy | Mistake cost | Straight-through | Model cost per claim | Active time per claim | Run time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full at N=25 | 84% | 84% | $962.00 | 88% | $0.00127 | 183.0 s | 240.9 s |
| Held-out tiny at N=5 | 60% | 40% | $1,620.00 | 60% | $0.00123 | 58.1 s | 89.4 s |

The dispatch tag returned traces for all 25 claim-and-thread sessions. Browser checks used the installed Playwright Chromium because the MCP browser's Chrome executable was unavailable. [Langfuse Observations API](https://langfuse.com/docs/api-and-data-platform/features/public-api#observations-api-v2)

## Checks

`npm run check` passed without `.env` in place, with 130 Python, 32 dashboard and 8 browser tests. Tests use seeded fixtures and stubbed model calls. The Playwright suite starts its own backend and dashboard on ports 8001 and 5174 and an agent-service stand-in on 8003.
