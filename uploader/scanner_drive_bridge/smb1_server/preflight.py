"""Validate receiver addresses without starting a listener or reading Drive secrets."""

import sys

from ..config import ConfigError, ScannerNetwork


def main() -> int:
    try:
        ScannerNetwork.from_env()
    except ConfigError as exc:
        print(f"Scanner address check failed: {exc}", file=sys.stderr)
        return 1
    print("Scanner address settings valid. Network access and authentication were not tested.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
