import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.store import ROOT, Store

DATA = ROOT / "data"


def test_seeded_queue_and_claim_detail(client: TestClient) -> None:
    seed = json.loads((DATA / "claims.json").read_text(encoding="utf-8"))
    queue = client.get("/api/claims")
    assert queue.status_code == 200
    assert len(queue.json()) == 25
    assert [claim["claim_id"] for claim in queue.json()] == [
        claim["claim_id"] for claim in seed
    ]
    assert {claim["status"] for claim in queue.json()} == {"waiting"}
    response = client.get("/api/claims/CLM-1001")
    assert response.status_code == 200
    claim = response.json()
    assert claim["story"] == seed[0]["story"]
    assert claim["incident_date"] == seed[0]["incident_date"]
    assert claim["items"] == seed[0]["items"]
    assert claim["documents"] == seed[0]["documents"]
    assert claim["policy"]["policy_id"] == seed[0]["policy_id"]
    assert claim["plan"]["plan"] == claim["policy"]["plan"]
    assert claim["previous_claims"][0]["claim_id"] == "CLM-0412"
    assert client.get("/api/claims/unknown").status_code == 404


def test_seeding_only_needs_pilot_sources(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    for filename in (
        "claims.json",
        "policies.json",
        "customers.json",
        "plans.json",
        "handlers.json",
        "company.json",
        "policy_wording.md",
    ):
        shutil.copyfile(DATA / filename, data / filename)
    with TestClient(create_app(tmp_path / "test.sqlite3", data)) as client:
        response = client.get("/api/policy-wording")
        assert response.status_code == 200
        assert response.json() == {
            "text": (DATA / "policy_wording.md").read_text(encoding="utf-8")
        }
        assert len(client.get("/api/claims").json()) == 25
        assert client.get("/api/claims-manual").status_code == 404
        assert client.get("/api/evals").status_code == 404


def test_reopening_preserves_order_and_state(tmp_path: Path) -> None:
    path = tmp_path / "local" / "test.sqlite3"
    store = Store(path, DATA)
    with TestClient(create_app(path)) as client:
        before = client.get("/api/claims").json()
        with store.connect() as conn:
            conn.execute(
                "UPDATE claims SET status = 'in_progress' WHERE claim_id = ?",
                ("CLM-1001",),
            )
    with TestClient(create_app(path)) as client:
        before[0]["status"] = "in_progress"
        assert client.get("/api/claims").json() == before


def test_openapi_operations(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    operations = [operation for path in paths.values() for operation in path.values()]
    ids = {operation["operationId"] for operation in operations}
    assert {"health", "list_claims", "get_claim", "get_policy_wording"} <= ids
    assert len(ids) == len(operations)
    for operation in operations:
        assert len(operation["description"].splitlines()) == 1
        assert all(field["required"] for field in operation.get("parameters", []))
        assert operation.get("requestBody", {"required": True})["required"]
