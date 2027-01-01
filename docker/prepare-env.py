"""Create local secrets once. This script never starts Docker or echoes a key."""

import secrets
from pathlib import Path

if __name__ == "__main__":
    file = Path(__file__).resolve().with_name(".env")
    try:
        with file.open("x", encoding="ascii") as handle:
            for name in ("SEARXNG_SECRET", "TRADERADAR_CRAWL4AI_TOKEN"):
                handle.write(f"{name}={secrets.token_hex(32)}\n")
    except FileExistsError:
        print("docker/.env already exists. No changes made.")
    else:
        print("Created docker/.env. Keep it private.")
