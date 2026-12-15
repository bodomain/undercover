# Status

The claims pilot is built. FastAPI seeds 25 waiting claims into SQLite. The UnderCover Agent reads the policy wording through the API, records an approval, decline or referral, and logs its activity. The dashboard shows the queue, claim details, decisions, live activity, and the agent's read-only instructions. SQLite records simulated payments. Payouts above $1,000 wait for a handler to sign off in the dashboard.

## Run locally

From the repository root, install the dependencies and start the backend and dashboard.

```sh
uv sync
npm install
npm run dev
```

Open the dashboard at <http://localhost:5173> or the API docs at <http://localhost:8000/docs>. The default database is `undercover.sqlite3` in the repository root. Set `UNDERCOVER_DB_PATH` in the process environment to use a different file.

The agent uses OpenCode Console. Set `OPENCODE_API_KEY` in the root `.env` file and make sure your Console account has credits. The default model is `gpt-6-luna` with low reasoning effort. Set `MODEL_NAME` in `.env` to use another OpenCode Console model, such as `gpt-6-sol`. OpenCode reserves its free chat models for the OpenCode client. See the [OpenCode inference documentation](https://opencode.ai/docs/console/api/inference).

With the backend running, use either command in a second terminal.

```sh
uv run -m agent
uv run -m agent CLM-1001
```

The first command works all waiting claims in queue order. The second works one claim. If a simulated payment fails after a decision has been recorded, retry the payment from the API docs using the saved approval's `approved_amount_cents`. The API returns the existing payment if a retry follows a successful write.

## Check the build

Run `npm run check` at the repository root. Tests use scripted model responses or deterministic API operations. Playwright starts its own backend and dashboard and seeds its SQLite database in `e2e/test-results/`, separate from the development database.
