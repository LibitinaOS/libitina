"""Install the bundled Velocity flag definitions."""

import argparse
from pathlib import Path

from velocity import FLAGS_PATH, _write_atomic


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/"),
                        help="install into this root filesystem")
    args = parser.parse_args()

    source = Path(__file__).with_name(FLAGS_PATH.name)
    target = args.root / FLAGS_PATH.relative_to("/")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(target, source.read_text(encoding="utf-8"))
    except OSError as exc:
        parser.exit(1, f"Velocity: {exc}\n")


if __name__ == "__main__":
    main()
