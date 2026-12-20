"""Compatibility command for fetching and cleaning a fresh air-quality snapshot."""

from pathlib import Path
import subprocess
import sys


PROJECT = Path(__file__).resolve().parent


def main() -> None:
    subprocess.run(
        [sys.executable, str(PROJECT / "scripts" / "run_pipeline.py"), "--source", "air_quality"],
        cwd=PROJECT,
        check=True,
    )


if __name__ == "__main__":
    main()
