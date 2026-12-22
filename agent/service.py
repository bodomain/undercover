"""The agent's service, on port 8002: a sign-off reaches it here, and the claim
it names is picked back up. Start it with npm run dev, beside the backend and the
dashboard, which passes .env with DATABASE_URL: the claim's saved progress lives
on Supabase, so the service needs it. uv run -m agent still starts runs from the
command line.
"""

from fastapi import FastAPI
from langfuse import get_client
from pydantic import BaseModel

from agent import api
from agent.harness import carry_on, claim_agent, model, postgres_saver

app = FastAPI(title="UnderCover Agent")


class Report(BaseModel):
    """How picking a claim back up ended."""

    claim_id: str
    report: str


@app.post("/api/claims/{claim_id}/signed-off", operation_id="signed_off")
def signed_off(claim_id: str) -> Report:
    """Pick up the claim a handler has signed off, and pay it."""
    with postgres_saver() as saver:
        agent = claim_agent(model(), saver)
        line = carry_on(api.get_claim(claim_id), agent)
    get_client().flush()  # the claim's traces reach Langfuse before the reply
    return Report(claim_id=claim_id, report=line)
