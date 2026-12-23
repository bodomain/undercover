# Plan for the claims swarm and scoreboard

The dispatcher works the queue in parallel and gives handlers a run summary from the claims records. Evaluations use the same dispatcher and claim agent on copies and show how the agent compares with the handlers.

Course sidenote from [the swarm brief](SWARM.md). Build the dispatcher in the style of [the Week 2 Day 4 lab](../labs/week2day4.ipynb), following the brief wherever they differ. Use OpenAI directly, as in the updated lab.

## Design

### Agent and dispatcher

- `agent/dispatcher.py` owns the model-free LangGraph workflow for both kinds of run. A list node gets the run's claims through `agent/api.py` and fans out one `Send` per claim to a worker. Invoke with `max_concurrency=N`. A dispatch selects in-progress and waiting queue claims by submission date, with claim ID as the tie-breaker, and records the ordered membership before fan-out. An evaluation selects the copies assigned to its run. The graph has no checkpointer and the backend owns run membership and results.
- The worker's only interface to the claim agent is one harness function that takes the claim ID and its run. The harness owns reading the claim, starting a waiting attempt or resuming an existing thread, recording model usage and elapsed work, and returning the outcome. Keep each claim's independently checkpointed graph and existing tools. Its instructions give it the goal of deciding the claim from the policy, evidence and claims manual and explaining that decision with the relevant section.
- Use LangGraph's `RetryPolicy` for `ModelRateLimitError` and `ModelTimeoutError`, with three worker invocations at most and backoff as in the lab. Let those errors escape the harness while the claim needs model work. Retry from its checkpoint with the same attempt and thread. The worker's `error_handler` records exhaustion as an in-progress outcome for a future dispatch and isolates unexpected worker errors. For other claim errors, use the backend's two-attempt rule and work a claim returned to waiting once more in the same dispatch. A committed decision and any approved payout due remain recoverable after a stop. Cover the crash windows before the first checkpoint and after decision but before payment. Make concurrent start, decision and payment mutations atomic in the backend.
- Give each claim invocation its own `PostgresSaver` backed by a process-wide psycopg pool so saver locks are independent. Set up checkpoint tables once, check connections on checkout, and let workers wait for a connection with a maximum of four per process. Let the saver borrow connections for checkpoint operations and release them before model calls or sign-off waits. Use a shared in-memory saver for SQLite development and tests. Postgres supports recovery across process restarts.
- `agent/service.py` owns start admission, background execution and recovery on startup. A dispatch and an evaluation share one admission slot. Startup marks interrupted runs stopped and clears stopped evaluation checkpoints, while queue claim checkpoints remain available. Dispatch and sign-off handling share a per-claim reservation so they cannot resume the same thread together. A dispatch skips a claim already being resumed by sign-off. The single-claim CLI uses the harness with no run.

### Run records and model usage

- Keep every agent-to-backend request in `agent/api.py`. Use `backend/agent_service.py` for backend-to-agent start and sign-off calls. The dashboard starts a run through the backend, which forwards N and the evaluation selection when applicable. The service reserves the slot, returns an acknowledgment, then creates the backend run and works in the background. The backend translates an occupied slot into a 409 and service unavailability into a clear start error. It writes no prerequisite run data during forwarding.
- The backend stores run type, status, N, model, reasoning effort, timestamps and membership. Persist per-run claim outcomes and build the dispatch summary from those records. Record decision counts, each held payout, claims left for a handler and claims still in progress. Persist completed run results so a later sign-off or dispatch cannot rewrite the prior summary. Track elapsed run time separately from the sum of claim work times.
- Keep the existing OpenAI Responses configuration with `OPENAI_API_KEY` and default `gpt-6-luna` at low reasoning effort. Restore `MODEL_NAME` for another OpenAI model ID and omit the reasoning option when overridden. Store the selected model and the reasoning setting, including none for an override, on each run.
- In the existing claim graph model node, write the response ID, claim, thread, attempt, run ID and usage through a backend operation. Use a stable response identity to deduplicate repeat writes and preserve separate responses if a replay actually calls the model again. Record input, cached input, cache-write and output tokens when reported. Compute estimated USD cost from the selected model's rates, including the cached-input and cache-write rates. Show unavailable pricing or usage explicitly and carry that through totals. [OpenAI's GPT-6 Luna pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)
- Attribute work and usage to the run that incurs them, including failed attempts. A later dispatch gets its own segment on the same thread and a stand-alone CLI or sign-off resume has no run. Measure active graph invocations, including model calls and tools, and add their durations across attempts. Exclude worker backoff and the sign-off gap. Persist timing as work progresses so a killed process contributes its last recorded work and excludes downtime. Tag each invocation trace with its run ID using `langfuse_tags` and keep the existing claim-and-thread session ID.

### Evaluation copies, scoring and dashboard

- Seed held-out source records and the answer key in backend-owned tables. Use the original queue claim records for the evaluation set. Choose tiny membership in the backend using the seeded labels. When an evaluation starts, create clean copies with fresh IDs in both the row and its stored claim record. Store each copy's run and source mapping for scoring. Queue queries, claim history and dispatch recovery exclude copies. Claim reads and model tools expose the copy's evidence and operational fields only. Scoring routes expose handler decisions to the dashboard. The agent service uses the same run membership and claim operations as dispatch and never requests scores or labels.
- Reuse the claim workflow on copies and scope all evaluation decisions, steps and simulated payments to copy IDs. A held approval is a finished evaluation result. Refuse sign-off on a copy in the backend and hide the form on its claim page. Use the checkpointer's thread deletion for evaluation work that has ended, including held and stopped copies. Preserve the copy's decision, reason, steps and recorded metrics for review. A resumed service marks interrupted evaluations stopped and a new evaluation creates a fresh set of copies.
- Backend scoring follows the lab. An undecided claim scores as a referral at $0. Decision accuracy is the share of matching decisions. Accuracy also requires an absolute payout difference of $1 or less. Mistake cost is $1,500 for a wrongful decline, the agent's payout for a wrongful approval, $50 for a needless referral, and the absolute payout difference on a matching approval. Straight-through is the share of non-referrals. Report average model cost and active time per claim, and the run's wall time. Use the selected copies as the denominator for a finished evaluation. For a stopped evaluation, show progress and partial records with a stopped status.
- Keep dashboard requests and response types in `dashboard/src/api.ts`. Reuse the existing polling, claim links, decision chips and formatting. The queue page gets the 1–25 concurrency selector, defaulting to 3, and a dispatch panel. Add a Scoreboard page with a form for set, full or tiny selection and concurrency, a newest-first list, and evaluation details with side-by-side decisions, payouts, misses and links to the copy's claim page. Use UnderCover's existing light and dark styling and make misses identifiable by text.
- Give each FastAPI operation one `operation_id`, a one-line docstring and required inputs where it takes input. Use a required nullable run ID where a call can be recorded outside a run. Keep run selection and accounting in the backend, graph execution in the harness, dispatch coordination in the dispatcher, and HTTP calls in the two client modules. Remove the queue agent, its middleware, queue instructions, to-do storage and API, old to-do browser test, and the no-argument and `--cap` CLI modes. Reseeding on SQLite and Supabase removes the old to-do table, clears run and evaluation data and clears obsolete checkpoints. Provide the brief's Windows-compatible `npm run seed` entry point using the existing seed module.

## Phase 1 — OpenAI configuration, usage and time

Add the recording operations and instrument the existing claim graph first so the same accounting works for a single claim and for both future run types.

- [x] Stubbed tests verify the default Responses model and low effort, an OpenAI `MODEL_NAME` override without a reasoning option, and the matching run metadata.
- [x] Synthetic responses verify ordinary, cached, cache-write and output token pricing, including missing usage and unknown prices. The usage operation stores one row per distinct response and succeeds when the same record is submitted twice.
- [x] Controlled-clock tests verify durations across failed attempts and recovery, exclude a simulated sign-off delay and retry backoff, and show that a resume in another run or without a run contributes only to its own accounting.
- [x] `uv run pytest -q` passes with stub models and the API schema test verifies all new operations.

## Phase 2 — Dispatch graph and durable execution

Replace the queue agent with the lab-style graph. Keep durable claim recovery and backend-enforced workflow rules so retries have the same behavior at every concurrency setting.

- [x] Dispatcher tests control worker start and finish with barriers. At N=1 claims start oldest first, and at N=3 and N=25 dispatch reaches the available parallelism without exceeding N. Include empty queues and tied submission dates.
- [x] Stubbed rate-limit and timeout tests verify resumption from the saved model step with the same thread and attempt, one decision and one payment. Exhausted retries leave the claim in progress while other claims finish. A later dispatch picks it up.
- [x] A non-transient failure is tried twice in the same dispatch and is left for a handler on a second failure. Tests also cover success on the second attempt, a claim already being resumed after sign-off, and the crash windows around starting and paying.
- [x] Checkpoint tests verify one saver per invocation over the shared bounded pool, independent claim threads, and cleanup of connections on failure. Concurrent backend tests verify one successful waiting-claim start and one decision and payment record per claim.
- [x] `uv run -m agent CLM-1001` still takes the single-claim path. The CLI parser rejects missing claim IDs and the former queue cap. The instructions API and page show the claim instructions.

## Phase 3 — Dispatch admission, queue controls and summary

Connect queue controls to the service and display structured results. This gives handlers the complete dispatch workflow before evaluations use the same admission slot.

- [x] Simultaneous start requests produce one acceptance and one HTTP 409. Test immediate acknowledgment while a worker is blocked, rejection of N outside 1–25, recovery of the slot after success or failure, and startup marking a persisted running dispatch stopped.
- [x] The backend forwards N to the stand-in service. If the service is unreachable, the queue shows that it needs to be running and the start creates no run.
- [x] A mixed-outcome fixture verifies persisted decision counts, each held payout, left-for-handler and in-progress rows, model cost and elapsed time. The finished summary remains stable when a later sign-off pays a claim.
- [x] Playwright starts a dispatch from the queue with default N=3 and a changed value, checks the request received by the stand-in, and sees linked claim rows and the summary update through polling without a refresh.

## Phase 4 — Evaluation copies and backend scoring

Add seeded source records, copy creation and score calculation after dispatch is stable. This makes the queue and evaluation use the same claim behavior while keeping the answer key behind scoring.

- [x] Both labelled sets produce 25 copies for a full run and five for a tiny run. Repeated evaluations use distinct copy IDs and independent progress. Tests verify unchanged queue records and counts, and that dispatch selection and recovery exclude copies.
- [x] `get_claim` returns the new ID and the copy's evidence and agent decision without handler answers or answer-key metadata. A sign-off request for a held copy returns 403. The held approval counts as completed with its payout and no payment, and its checkpoint is cleared.
- [x] A dispatch blocks an evaluation start and the reverse also returns 409. A stopped evaluation keeps its history, releases admission and has its checkpoints removed on service startup.
- [x] A hand-scored six-claim fixture covers a correct decline, an approval $1 high, an approval $10 high, a wrongful decline, a wrongful $200 approval and an undecided claim that should be approved. Verify decision accuracy 3/6, accuracy 2/6, mistakes $1,761 and straight-through 5/6. With $0.06 model cost, 30 seconds of active claim work and a 12-second wall time, verify $0.01 and 5 seconds per claim and 12 seconds for the run.
- [x] `npm run seed` on a disposable SQLite database empties the scoreboard and restores the 25-claim queue. The reseed path handles the legacy to-do table on both database engines.

## Phase 5 — Scoreboard and browser checks

Expose the evaluation operations and outcomes in the dashboard so a handler can start work, compare runs and inspect individual misses.

- [x] Playwright starts an evaluation and the stand-in receives N, set and full or tiny selection. A fixture played through the backend API appears newest first with model, reasoning effort, N, status and every score.
- [x] The evaluation detail shows handler and agent decisions and payouts, highlights misses with a label, and links to claim copies. Browser tests verify the held copy has no sign-off form and the queue counts match before and after the evaluation.
- [x] Check the queue, instructions, scoreboard and linked claim copy in the Playwright MCP browser in light and dark mode. Verify polling, keyboard access to the forms and clear messages for a busy or unavailable service.
- [x] `npm run check` passes with local `.env` credentials unavailable to the test processes.

## Phase 6 — Live verification and product docs

Run the brief's live scenarios once against Supabase with the default OpenAI model and record the results. Use one `npm run seed` before the sequence, then start `npm run dev`. Keep automated checks on stubs.

- [x] In the Playwright MCP browser, start a dispatch at N=3. Capture its claim start times and stop the port 8002 service processes partway through. On macOS use `lsof -ti tcp:8002` to identify the relevant processes and `kill -9` on their PIDs. On Windows identify them with `Get-NetTCPConnection -LocalPort 8002 -State Listen` and use `Stop-Process -Id <PID> -Force` for each relevant process.
- [ ] Restart `npm run dev`, verify the interrupted run shows as stopped, and start N=25. Verify the in-progress claims keep their thread and attempt and remaining claims overlap up to N. Compare wall time against the sum of claim times and compare fresh claims at N=3 and N=25. If fresh claims slow down, record where time went. Check that no claim failed for want of a connection and use the Supabase MCP server to verify at most 12 `postgres` user connections in `pg_stat_activity` during the dispatch.
- [x] Verify held queue payouts remain unpaid until sign-off, and sign off one through the dashboard. Confirm a single payment appears within five seconds.
- [x] Run a full evaluation-set evaluation at N=25 and a held-out tiny evaluation at N=5. Verify their rows, every score and linked claim details in the browser, and capture queue counts before and after.
- [x] Query Langfuse's API by the N=25 dispatch run ID tag and match its claim traces to the dispatch. Verify the traces retain their claim-and-thread sessions.
- [x] Update `docs/SPEC.md` queue workflow and visibility, retaining its Rules verbatim. Update `docs/TECH_STACK.md`, `docs/PROCESS.md` for the live run sequence, `docs/CODE_STANDARDS.md` rules 10 and 13, and `docs/STATUS.md` with commands, measured results and recovery behavior. Run `npm run check` again.

### Live verification notes

The browser checks used local Playwright Chromium because the MCP browser had no Chrome executable. Connection counts came directly from Supabase via SQL. The N=25 dispatch check is partly complete. All three interrupted claims kept their original threads and attempts, the dispatch reached 25 active claims and finished all of them, and sampled connections peaked at 10. The full N=25 evaluation verified the connection fix with zero claim errors. The interrupted N=3 run produced no completed baseline, and the original N=25 dispatch encountered pool timeouts before the fix. See [STATUS.md](STATUS.md) for measurements.
