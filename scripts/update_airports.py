"""Regenerate the bundled airport list (bridgeday/data/airports.csv) from OurAirports.

Usage:
    python scripts/update_airports.py               # download from ourairports.com
    python scripts/update_airports.py --from-file airports.csv
"""

from __future__ import annotations

import argparse
import urllib.request
from pathlib import Path

from bridgeday.airports import OURAIRPORTS_URL, trim_ourairports, write_trimmed

TARGET = Path(__file__).resolve().parent.parent / "bridgeday" / "data" / "airports.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-file", type=Path, help="use a local copy of OurAirports airports.csv")
    args = parser.parse_args()
    if args.from_file:
        raw = args.from_file.read_text(encoding="utf-8")
    else:
        with urllib.request.urlopen(OURAIRPORTS_URL, timeout=60) as response:  # noqa: S310
            raw = response.read().decode("utf-8")
    rows = trim_ourairports(raw)
    write_trimmed(rows, TARGET)
    print(f"wrote {len(rows)} airports to {TARGET}")


if __name__ == "__main__":
    main()
