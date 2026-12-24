"""One sync run: `python -m finance_tracker.sync`."""

import logging
import sys
import time

from finance_tracker import db
from finance_tracker.config import load_settings, setup_logging
from finance_tracker.core import run_sync
from finance_tracker.monobank import MonobankClient

EXIT_INTERRUPTED = 130

log = logging.getLogger(__name__)


def main() -> int:
    settings = load_settings()
    setup_logging(settings.data_dir)
    if not settings.mono_token:
        log.error("MONO_TOKEN is not set, see .env.example")
        return 1
    conn = db.connect(settings.db_path)
    try:
        with MonobankClient(settings.mono_token) as client:
            succeeded = run_sync(conn, client, settings.rules_path, now=lambda: int(time.time()))
    except KeyboardInterrupt:
        log.info("Interrupted, the next run will continue from the last saved window")
        return EXIT_INTERRUPTED
    finally:
        conn.close()
    return 0 if succeeded else 1


if __name__ == "__main__":
    sys.exit(main())
