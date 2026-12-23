"""Rebuild the database from data/, with: uv run -m backend.seed

On Supabase, run: uv run --env-file .env -m backend.seed
"""

import argparse
import os

from dotenv import load_dotenv

from backend.database import database_path, engine, seed


def main(*, load_env: bool = False) -> None:
    """Rebuild the database and say what it holds."""
    if load_env:
        load_dotenv()
    db = engine()
    where = (
        "the Supabase database in DATABASE_URL"
        if os.getenv("DATABASE_URL")
        else database_path().name
    )
    counts = seed(db)
    print(
        f"Seeded {counts['claims']} claims, {counts['policies']} policies, "
        f"{counts['customers']} customers and {counts['handlers']} handlers "
        f"into {where}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rebuild the UnderCover database.")
    parser.add_argument("--load-env", action="store_true", help="load the repo .env")
    main(load_env=parser.parse_args().load_env)
