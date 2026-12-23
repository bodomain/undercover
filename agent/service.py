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
from agent.harness import carry_on, claim_agent, model, reserve_claim

app = FastAPI(title="UnderCover Agent")


class Report(BaseModel):
    """How picking a claim back up ended."""

    claim_id: str
    report: str


@app.post("/api/claims/{claim_id}/signed-off", operation_id="signed_off")
def signed_off(claim_id: str) -> Report:
    """Pick up the claim a handler has signed off, and pay it."""
    with reserve_claim(claim_id, wait=True):
        claim = api.get_claim(claim_id)
        if claim["status"] == "in_progress":
            line = carry_on(claim, claim_agent(model()))
        else:
            line = f"{claim_id}  {claim['status']}"
    get_client().flush()  # the claim's traces reach Langfuse before the reply
    return Report(claim_id=claim_id, report=line)
