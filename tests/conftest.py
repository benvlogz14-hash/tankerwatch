"""Shared test setup.

aiosqlite runs each connection on a non-daemon thread. A test that fails before it closes its database leaves that
thread alive, and then Python never exits: the run hangs instead of reporting the failure. Daemon threads let it end.
"""
from functools import partial
from threading import Thread

import aiosqlite.core

aiosqlite.core.Thread = partial(Thread, daemon=True)
