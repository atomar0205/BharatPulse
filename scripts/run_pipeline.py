"""Fetch selected API sources, then clean successful snapshots from this run."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import uuid


PROJECT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", choices=("weather", "air_quality", "roads", "all"),
        action="append", help="Source to fetch. Default: weather and air_quality.",
    )
    args = parser.parse_args()
    sources = args.source or ["weather", "air_quality"]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + "-" + uuid.uuid4().hex[:8]
    command = [sys.executable, str(PROJECT / "scripts" / "ingest_data.py")]
    for source in sources:
        command.extend(["--source", source])
    command.extend(["--run-id", run_id])
    ingestion = subprocess.run(command, cwd=PROJECT, check=False)

    # Clean even if one source failed, so successful sources from the same run
    # still become available in processed/.
    cleaning = subprocess.run(
        [sys.executable, str(PROJECT / "scripts" / "clean_data.py"), "--run-id", run_id],
        cwd=PROJECT,
        check=False,
    )
    if ingestion.returncode or cleaning.returncode:
        raise SystemExit("Pipeline finished with an error; inspect data/review/ run reports.")


if __name__ == "__main__":
    main()
