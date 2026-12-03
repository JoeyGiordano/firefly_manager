#!/usr/bin/env python3
"""Start the local review app:  python main.py"""
from __future__ import annotations

import logging
import sys
import threading
import webbrowser

import settings
from core import settings_store
from core.logging_setup import configure_logging


def main() -> int:
    settings_store.apply_all()
    if settings.HOST not in settings.LOOPBACK_HOSTS:
        print(f"Refusing to start: settings.HOST={settings.HOST!r} is not a loopback address.\n"
              "This app handles financial data and a Firefly API token; it must stay local.")
        return 2
    for d in (settings.DATA_DIR, settings.PENDING_BATCHES_DIR, settings.PROCESSED_DIR,
              settings.REJECTED_DIR, settings.INCOMING_DIR):
        d.mkdir(parents=True, exist_ok=True)
    configure_logging()
    from review.app import create_app
    app = create_app()
    url = f"http://{settings.HOST}:{settings.PORT}/"
    logging.getLogger(__name__).info("Serving on %s (Ctrl+C to stop)", url)
    if settings.OPEN_BROWSER_ON_START:
        threading.Timer(settings.BROWSER_OPEN_DELAY_SECONDS, lambda: webbrowser.open(url)).start()
    app.run(host=settings.HOST, port=settings.PORT, debug=False, use_reloader=False, threaded=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
