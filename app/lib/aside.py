"""Work that would keep everyone waiting, done beside the server's one thread.

In production a gevent worker serves everybody from one thread, and changes from one request to another only while one
waits for the network. Checking a password is slow on purpose (about 70 ms of arithmetic), so each sign-in made
everyone else wait that long. In a thread of its own the others go on meanwhile: scrypt lets go of Python's lock."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

ResultT = TypeVar('ResultT')

# At once. Each scrypt takes 32 MB while it runs, and more threads than processors finish no sooner.
THREADS = 2
_pool: Any = None


def run_aside(function: Callable[..., ResultT], *args: Any) -> ResultT:
    """function(*args), in another thread under gevent; the caller waits for it, and nobody else. The function must not
    use the database or the request. Outside gevent (tests, flask run, the CLI) it is an ordinary call."""
    global _pool
    monkey = sys.modules.get('gevent.monkey')
    if monkey is None or not monkey.is_module_patched('socket'):
        return function(*args)
    if _pool is None:  # On first use, so in the worker and not in the process it is forked from.
        from gevent.threadpool import ThreadPool

        _pool = ThreadPool(THREADS)
    return _pool.apply(function, args)
