# Status

The FastAPI backend seeds the 25-claim queue into SQLite. The queue, claim details and policy wording are available through the API. The API also records decisions and simulated payments. Payouts above $1,000 require handler sign-off before the backend records a payment. The agent and dashboard still use the health check.

Run `uv sync` and `npm install` at the repository root, then `npm run dev`. The API is at http://localhost:8000/docs and the dashboard is at http://localhost:5173. Run `npm run check` to check the build.

The default database is `undercover.sqlite3` in the repository root. Set `UNDERCOVER_DB_PATH` in the process environment to use a different file.
