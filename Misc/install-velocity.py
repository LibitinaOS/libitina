#!/usr/bin/env python3
"""Install the Velocity command and systemwide flag definitions."""

import argparse
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()

    source = Path(__file__).resolve().parents[1] / "Velocity"
    try:
        subprocess.run([sys.executable, source / "init.py"], check=True)
        subprocess.run(
            ["install", "-D", "-T", "-m", "0755", source / "velocity.py",
             "/usr/local/bin/velocity"],
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except OSError as exc:
        parser.exit(1, f"Velocity: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
