"""Rebuild the database from data/, with: uv run -m backend.seed

On Supabase, run: uv run --env-file .env -m backend.seed
"""

import os

from backend.database import database_path, engine, seed


def main() -> None:
    """Rebuild the database and say what it holds."""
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
    main()
