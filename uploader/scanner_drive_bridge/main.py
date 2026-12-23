"""Entrypoint: `python -m scanner_drive_bridge.main [healthcheck]`."""
from __future__ import annotations

import logging
import signal
import sys
from collections.abc import Callable
from contextlib import ExitStack
from typing import Optional

from .config import Config, ConfigError, ScannerNetwork
from .health import failure_reason
from .scanner import StabilityTracker
from .smb1_server import SMB1Server
from .smb1_server.handler import ScannerHandler
from .smb1_server.negotiate import Negotiation
from .state import StateStore
from .synology import SynologyDriveClient
from .worker import Worker

logger = logging.getLogger(__name__)


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _build_worker(config: Config, resources: ExitStack) -> Worker:
    state = StateStore(config.state_db_path)
    resources.callback(state.close)
    client = SynologyDriveClient(
        host=config.synology_host,
        username=config.synology_username,
        password=config.synology_password,
        verify=config.synology_verify_tls,
        ca_file=config.synology_ca_file,
        otp_code=config.synology_otp_code,
        timeout=config.http_timeout_seconds,
    )
    stability = StabilityTracker(config.stability_checks, config.stability_interval_seconds)
    return Worker(config, client, state, stability)


def run_healthcheck(config: Optional[Config] = None) -> int:
    try:
        config = config or Config.from_env()
        reason = failure_reason(config)
    except ConfigError:
        reason = "invalid configuration"
    if reason:
        print(f"UNHEALTHY: {reason}")
        return 1

    print("healthy")
    return 0


def main(
    argv: Optional[list] = None,
    *,
    admit: Callable[[Negotiation, bytes], int | None] | None = None,
) -> int:
    argv = sys.argv[1:] if argv is None else argv

    if argv and argv[0] == "healthcheck":
        return run_healthcheck()

    try:
        config = Config.from_env()
        receiver = None
        if admit is not None:
            network = ScannerNetwork.from_env()
            receiver = SMB1Server(network, ScannerHandler(config.incoming_dir, "printshare", admit))
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 1

    _configure_logging(config.log_level)
    with ExitStack() as resources:
        worker = _build_worker(config, resources)

        def _handle_signal(signum, _frame):
            worker.request_stop()

        for signum in (signal.SIGTERM, signal.SIGINT):
            previous = signal.signal(signum, _handle_signal)
            resources.callback(signal.signal, signum, previous)
        worker.run_forever(receiver)
    return 0


if __name__ == "__main__":
    sys.exit(main())
