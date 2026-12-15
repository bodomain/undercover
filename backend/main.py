"""The UnderCover backend."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request

from backend.store import ROOT, Store

router = APIRouter(prefix="/api")


def get_store(request: Request) -> Store:
    return cast("Store", request.app.state.store)


ClaimsStore = Annotated[Store, Depends(get_store)]


@router.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@router.get("/claims", operation_id="list_claims")
def list_claims(store: ClaimsStore) -> list[dict[str, Any]]:
    """List claims in queue order."""
    return store.list_claims()


@router.get("/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, store: ClaimsStore) -> dict[str, Any]:
    """Read the claim and its policy, plan, and customer history."""
    claim = store.get_claim(claim_id)
    if claim is None:
        raise HTTPException(404, "Claim not found.")
    return claim


@router.get("/policy-wording", operation_id="get_policy_wording")
def get_policy_wording(store: ClaimsStore) -> dict[str, str]:
    """Read the policy wording."""
    return {"text": store.policy_wording()}


def create_app(db_path: Path, data_dir: Path = ROOT / "data") -> FastAPI:
    store = Store(db_path, data_dir)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        yield

    app = FastAPI(title="UnderCover", lifespan=lifespan)
    app.state.store = store
    app.include_router(router)
    return app


app = create_app(
    Path(os.getenv("UNDERCOVER_DB_PATH", str(ROOT / "undercover.sqlite3")))
)
