"""Threads for background work: pulls, the masked copy, pushes, translation.

Page reads use asyncio's shared pool, which holds only a few threads more than the machine has cores.
A dozen pulls waiting for the lake's write lock would fill it, and every page would queue behind them.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

WORKERS = 24  # above the scheduler's concurrency, so a push or a translation never waits for pulls
_POOL = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="openua-background")


async def in_background(work: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """``asyncio.to_thread`` on the background pool."""
    return await asyncio.get_running_loop().run_in_executor(_POOL, functools.partial(work, *args, **kwargs))
