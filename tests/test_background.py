"""Background work has threads of its own: pages answer while every pull waits for the lake."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from openua.background import in_background

MORE_THAN_THE_SHARED_POOL = 20


def test_a_page_read_does_not_wait_behind_blocked_pulls() -> None:
    lock = threading.Event()

    async def scene() -> str:
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        pulls = [asyncio.create_task(in_background(lock.wait, 10)) for _ in range(MORE_THAN_THE_SHARED_POOL)]
        await asyncio.sleep(0)
        try:
            return await asyncio.wait_for(asyncio.to_thread(lambda: "page"), timeout=2)
        finally:
            lock.set()
            await asyncio.gather(*pulls)

    assert asyncio.run(scene()) == "page"


def test_arguments_results_and_errors_pass_through() -> None:
    assert asyncio.run(in_background(lambda a, b=0: a + b, 2, b=3)) == 5
    with pytest.raises(ZeroDivisionError):
        asyncio.run(in_background(lambda: 1 / 0))
