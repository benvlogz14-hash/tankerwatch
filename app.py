"""TankerWatch launcher.

Starts the FastAPI/uvicorn server in a background thread, waits for the port, then opens the
UI in a native ``pywebview`` window (if installed) or in the default browser. Ctrl-C or closing
the window shuts the server down cleanly.

Usage::

    python app.py                       # window (or browser) on the configured port
    python app.py --headless --port 9000 --mode live
    python app.py --open                # force opening the browser even if open_browser=false
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import sys
import threading
import time
import webbrowser
from typing import Optional

DEFAULT_WIDTH, DEFAULT_HEIGHT = 1380, 860
MIN_SIZE = (1024, 700)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="tankerwatch", description="TankerWatch — tanker tracking & oil signals")
    p.add_argument("--headless", action="store_true", help="run the server only; no window, no browser")
    p.add_argument("--port", type=int, default=None, help="HTTP port (default from config, 8765)")
    p.add_argument("--host", default=None, help="bind address (default from config, 127.0.0.1)")
    p.add_argument("--mode", choices=["simulation", "hybrid", "live"], default=None,
                   help="data mode override (sets TW_DATA_MODE)")
    p.add_argument("--open", action="store_true", help="open the system browser instead of / in addition to the window")
    p.add_argument("--no-window", action="store_true", help="skip pywebview even if installed; use the browser")
    p.add_argument("--log-level", default=None, help="DEBUG|INFO|WARNING (default from config)")
    return p.parse_args(argv)


def apply_env(args: argparse.Namespace) -> None:
    """Translate CLI flags into TW_* environment overrides *before* tankerwatch.config loads."""
    if args.mode:
        os.environ["TW_DATA_MODE"] = args.mode
    if args.port:
        os.environ["TW_APP__PORT"] = str(args.port)
    if args.host:
        os.environ["TW_APP__HOST"] = args.host
    if args.log_level:
        os.environ["TW_APP__LOG_LEVEL"] = args.log_level.upper()


def wait_for_port(host: str, port: int, timeout: float = 30.0) -> bool:
    """Block until something accepts TCP connections on host:port (or timeout)."""
    deadline = time.monotonic() + timeout
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((probe_host, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def port_in_use(host: str, port: int) -> bool:
    """True when nothing can bind host:port right now (another TankerWatch, or something else, holds it).

    uvicorn binds from its own thread, so ``wait_for_port`` alone cannot tell "our server is up" from
    "a stale copy already answers there"; this is checked before the server thread starts.
    """
    bind_host = host or "0.0.0.0"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if os.name == "posix":
                # As uvicorn does: without it, connections left over from a copy that was just closed read as "in
                # use" for about a minute, and a restart is refused. Not on Windows, where the option would allow
                # binding over a running copy.
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((bind_host, port))
    except OSError:
        return True
    return False


class ServerThread:
    """uvicorn.Server driven from a daemon thread with a cooperative shutdown."""

    def __init__(self, host: str, port: int, log_level: str) -> None:
        import uvicorn
        from tankerwatch.api import app

        self.host, self.port = host, port
        config = uvicorn.Config(app, host=host, port=port, log_level=log_level.lower(), access_log=False,
                                ws_ping_interval=20, ws_ping_timeout=20)
        self.server = uvicorn.Server(config)
        # signal handling belongs to the main thread; uvicorn must not install its own here
        self.server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self.thread = threading.Thread(target=self.server.run, name="uvicorn", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self.server.should_exit = True
        self.thread.join(timeout)
        if self.thread.is_alive():
            self.server.force_exit = True
            self.thread.join(5)

    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        return f"http://{host}:{self.port}/"


class Api:
    """Methods exposed to the page as ``window.pywebview.api.*`` (title-bar window buttons in web/app.js).

    Every method is defensive: pywebview backends differ (EdgeChromium, GTK, Cocoa, Qt) and some do not
    implement every window operation; failures are logged, never raised into the page.
    """

    def __init__(self) -> None:
        self.window = None  # set by try_webview() once the window exists
        self._maximized = False

    def _win(self):
        if self.window is not None:
            return self.window
        try:
            import webview  # type: ignore
            return webview.windows[0] if webview.windows else None
        except Exception:  # noqa: BLE001
            return None

    def minimize(self) -> bool:
        w = self._win()
        try:
            if w is not None:
                w.minimize()
                return True
        except Exception as e:  # noqa: BLE001
            logging.getLogger("tankerwatch.app").warning("minimize failed: %s", e)
        return False

    def toggle_maximize(self) -> bool:
        w = self._win()
        try:
            if w is not None:
                if self._maximized:
                    w.restore()
                else:
                    w.maximize()
                self._maximized = not self._maximized
                return self._maximized
        except Exception as e:  # noqa: BLE001
            logging.getLogger("tankerwatch.app").warning("toggle_maximize failed: %s", e)
        return self._maximized

    def close(self) -> bool:
        w = self._win()
        try:
            if w is not None:
                w.destroy()
                return True
        except Exception as e:  # noqa: BLE001
            logging.getLogger("tankerwatch.app").warning("close failed: %s", e)
        return False

    def version(self) -> str:
        try:
            from tankerwatch import __version__
            return str(__version__)
        except Exception:  # noqa: BLE001
            return "unknown"


def try_webview(title: str, url: str) -> bool:
    """Open a native window with pywebview. Returns False if pywebview is not importable."""
    try:
        import webview  # type: ignore
    except Exception:  # noqa: BLE001 - optional dependency
        return False
    api = Api()
    window = webview.create_window(title, url, width=DEFAULT_WIDTH, height=DEFAULT_HEIGHT, min_size=MIN_SIZE,
                                   js_api=api, frameless=False, text_select=True)
    api.window = window
    webview.start()
    return True


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    apply_env(args)

    from tankerwatch.config import settings  # import after env overrides

    host = str(settings.get("app.host", "127.0.0.1"))
    port = int(settings.get("app.port", 8765))
    log_level = str(settings.get("app.log_level", "INFO"))
    title = str(settings.get("app.window_title", "TankerWatch"))
    logging.basicConfig(level=getattr(logging, log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    log = logging.getLogger("tankerwatch.app")

    if port_in_use(host, port):
        log.error("server did not start on %s:%d (port in use?) — another TankerWatch may already be running; "
                  "close it or start with --port %d", host, port, port + 1)
        return 2
    server = ServerThread(host, port, log_level)
    server.start()
    if not wait_for_port(host, port) or not server.thread.is_alive():
        log.error("server did not start on %s:%d (port in use?)", host, port)
        server.stop()
        return 2
    log.info("TankerWatch %s mode at %s", settings.data_mode, server.url)
    try:  # one database per data mode (db.py); say which file this run writes
        from tankerwatch.db import db_path_for_mode
        log.info("database: %s", db_path_for_mode(settings.data_mode))
    except Exception:  # noqa: BLE001 - informational only
        pass

    stop_event = threading.Event()

    def _sig(*_: object) -> None:
        stop_event.set()

    for s in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(s, _sig)
        except (ValueError, OSError):  # not main thread / unsupported
            pass

    try:
        if args.headless:
            log.info("headless: Ctrl-C to stop")
            while not stop_event.is_set() and server.thread.is_alive():
                stop_event.wait(0.5)
            return 0

        open_browser = args.open or bool(settings.get("app.open_browser", True))
        if not args.no_window and not args.open:
            if try_webview(title, server.url):   # blocks until the window is closed
                return 0
            log.info("pywebview not available; falling back to the browser")
        if open_browser:
            webbrowser.open(server.url)
        print(f"TankerWatch running at {server.url}  (Ctrl-C to stop)")
        while not stop_event.is_set() and server.thread.is_alive():
            stop_event.wait(0.5)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        log.info("shutting down…")
        server.stop()


if __name__ == "__main__":
    sys.exit(main())
