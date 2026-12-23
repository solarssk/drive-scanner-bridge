"""Offline address check with optional deployment validation."""

import sys

from ..config import ConfigError, ScannerNetwork, validate_receiver_deployment


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args not in ([], ["--deployment"]):
        print("Usage: preflight [--deployment]", file=sys.stderr)
        return 2
    try:
        ScannerNetwork.from_env()
        if args:
            validate_receiver_deployment()
    except ConfigError as exc:
        print(f"Scanner preflight failed: {exc}", file=sys.stderr)
        return 1
    print("Deployment settings valid." if args else "Scanner address settings valid.")
    print("Network access and authentication were not tested.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
