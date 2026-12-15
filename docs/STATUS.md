# Status

The FastAPI backend seeds the 25-claim queue into SQLite. The queue, claim details and policy wording are available through the API. The API also records decisions and simulated payments. Payouts above $1,000 require handler sign-off before the backend records a payment. The UnderCover Agent records decisions and activity through the backend. The dashboard shows the queue, claim details, decisions, live activity, and the read-only agent instructions. Handlers can sign off from a pending claim to record the simulated payment.

Run `uv sync` and `npm install` at the repository root, then `npm run dev`. The API is at http://localhost:8000/docs and the dashboard is at http://localhost:5173. Run `npm run check` to check the build.

The default database is `undercover.sqlite3` in the repository root. Set `UNDERCOVER_DB_PATH` in the process environment to use a different file.

Set `OPENROUTER_API_KEY` in the root `.env` file. Optionally set `MODEL_NAME` there to choose a model such as `openrouter/free`. The default is `openai/gpt-6-luna` with low reasoning effort.

With the backend running, use `uv run -m agent` for all waiting claims in queue order or `uv run -m agent CLM-1001` for one claim.
