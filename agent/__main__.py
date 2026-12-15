"""Run the claims agent from the command line."""

import argparse
import sys
from uuid import uuid4

import httpx

from agent.main import backend, read_json, run


def waiting_claims() -> list[str]:
    with backend() as client:
        return [
            claim["claim_id"]
            for claim in read_json(client, "/api/claims")
            if claim["status"] == "waiting"
        ]


def failure_message(error: Exception) -> str:
    if isinstance(error, httpx.HTTPStatusError):
        response = error.response
        if response.status_code in (404, 409) and response.headers.get(
            "content-type", ""
        ).startswith("application/json"):
            return str(response.json().get("detail", error))
    return str(error)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run -m agent", description="Run the UnderCover Agent."
    )
    parser.add_argument("claim_id", nargs="?", help="Process only this claim ID.")
    options = parser.parse_args(argv)
    try:
        claim_ids = [options.claim_id] if options.claim_id else waiting_claims()
    except httpx.HTTPError as error:
        print(f"Could not load the queue. {error}", file=sys.stderr)
        return 1
    if not claim_ids:
        print("No waiting claims.")
        return 0
    failed = False
    for claim_id in claim_ids:
        try:
            print(f"{claim_id}: {run(claim_id, uuid4().hex)}")
        except Exception as error:
            print(f"{claim_id}: {failure_message(error)}", file=sys.stderr)
            for note in getattr(error, "__notes__", []):
                print(note, file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
