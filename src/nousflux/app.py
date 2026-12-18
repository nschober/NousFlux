"""Cross-platform desktop launcher for the local NousFlux dashboard."""
from __future__ import annotations

import argparse
import queue
import threading
import time
import webbrowser

from . import web


def start_local_service() -> tuple[str, threading.Event]:
    """Start the sensor service on loopback and return its unguessable port URL."""
    selected_port: queue.Queue[int] = queue.Queue(maxsize=1)
    stop = threading.Event()
    worker = threading.Thread(
        target=web.serve,
        args=("127.0.0.1", 0, selected_port.put, stop),
        name="nousflux-service",
        daemon=True,
    )
    worker.start()
    try:
        port = selected_port.get(timeout=8)
    except queue.Empty as error:
        stop.set()
        raise RuntimeError("NousFlux local service did not start") from error
    return f"http://127.0.0.1:{port}/", stop


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch the NousFlux desktop application")
    parser.add_argument("--browser", action="store_true",
                        help="open the local app in the default browser instead of a desktop window")
    parser.add_argument("--dashboard", action="store_true",
                        help="skip the first-run device wizard and open the live dashboard")
    args = parser.parse_args(argv)
    url, stop = start_local_service()
    launch_url = url if args.dashboard else url + 'setup'
    try:
        if args.browser:
            webbrowser.open(launch_url)
            while True:
                time.sleep(1)
        try:
            import webview
        except ImportError:
            webbrowser.open(launch_url)
            print(f"NousFlux is running at {launch_url}; press Ctrl+C to stop.")
            while True:
                time.sleep(1)
        window = webview.create_window("NOUSFLUX", launch_url, width=1200, height=760,
                                       min_size=(900, 560))
        webview.start()
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()


if __name__ == "__main__":
    raise SystemExit(main())
