"""Things built on first use are built once, however many requests ask for them at the same moment.

`functools.lru_cache` keeps what a function returned, but it does not stop two threads that both find nothing kept
from both running the function. For a store that means two objects on one database: each creates the tables (on a
new PostgreSQL schema the second fails with a duplicate-key error from the catalogue), each seeds its files while
the other reads them, and each has locks of its own. `built_once` wraps such a cached builder so that looking a
thing up and building it happen under a lock.

By default the lock is one for each thing (each builder and each set of arguments): building one store never holds
up a request for another, and asking for a store that exists waits for nobody. Builders whose things must not be
built at the same moment even when they differ share a lock (`together`): every workspace creates the same tables
on PostgreSQL, so workspaces are built one at a time.

The locks are re-entrant. A builder may ask for another while it builds; that cannot lock two threads against each
other unless two builders each need the other, which would not work with one thread either."""
from __future__ import annotations

import threading
from functools import wraps


def built_once(cached=None, *, together: threading.RLock | None = None):
    """Wrap a function cached with `functools.lru_cache`; use as `@built_once` or `@built_once(together=lock)`.
    `cache_clear` stays available on the result."""
    def wrap(cached):
        locks: dict[tuple, threading.RLock] = {}
        guard = threading.Lock()

        def lock_for(args, kwargs):
            if together is not None:
                return together
            key = (args, tuple(sorted(kwargs.items())))
            with guard:
                if key not in locks:
                    locks[key] = threading.RLock()
                return locks[key]

        @wraps(cached)
        def get(*args, **kwargs):
            with lock_for(args, kwargs):
                return cached(*args, **kwargs)

        get.cache_clear = cached.cache_clear
        return get

    return wrap(cached) if cached is not None else wrap
