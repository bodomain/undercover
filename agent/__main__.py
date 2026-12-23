"""Work a single claim with the UnderCover Agent."""

import argparse
import logging
import sys

from dotenv import load_dotenv

from agent import api
from agent.harness import claim_agent, close_checkpointers, model, work_claim


def main(args: list[str]) -> None:
    """Work the claim named on the command line."""
    parser = argparse.ArgumentParser(
        prog="uv run -m agent", description="Work one claim."
    )
    parser.add_argument("claim_id", help="the claim to work")
    options = parser.parse_args(args)
    try:
        work_claim(options.claim_id, claim_agent(model()))
    except api.Refused as refusal:
        parser.exit(1, f"{options.claim_id}  not started: {refusal}\n")
    finally:
        close_checkpointers()


if __name__ == "__main__":
    load_dotenv(override=True)
    logging.basicConfig(format="%(message)s", stream=sys.stdout)
    logging.getLogger("agent").setLevel(logging.INFO)
    main(sys.argv[1:])
